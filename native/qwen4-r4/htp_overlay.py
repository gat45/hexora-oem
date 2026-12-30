"""Generate an independent host + DSP supplement. Rebuild BOTH binaries in a fresh tree."""
from pathlib import Path
import difflib,re,sys
from overlay import once
PREFIX='ggml/src/ggml-hexagon/'

def graph(s):
    inc='#include "ggml-hexagon-internal.h"' if '#include "ggml-hexagon-internal.h"' in s else '#include "htp/htp-ops.h"'
    s=once(s,inc,inc+'\n#include "htp/hxns-htp.h"')
    return once(s,'    o.opcode = node.opcode;','''    o.opcode = node.opcode;
    hxns_tag(o, hxns_enabled() && node.node ? node.node->name : nullptr);''')

def session(s):
    if '#include "htp/hxns-htp.h"' not in s:
        s=once(s,'#include "ggml-hexagon-internal.h"','#include "ggml-hexagon-internal.h"\n#include "htp/hxns-htp.h"')
    compiled='memcpy(m_ptr, ops_src,  o_size);' if 'ops_src,  o_size' in s else 'memcpy(m_ptr, cb.h_ops.data() + start_op,  o_size);'
    for anchor,ptr in [('memcpy(o_ptr, (const void *) (op_batch->h_ops.data() + start_op), o_size);','o_ptr'),
                       (compiled,'m_ptr')]:
        s=once(s,anchor,anchor+'''
    hxns_send(dbuf.ptr,dbuf.size,shm_blk_size,(const htp_op_desc *)'''+ptr+''',req.n_ops,dbuf.size);''')
    pop='uint8_t * p_ptr = m_ptr + (b_size + t_size + o_size);'
    return once(s,pop,pop+'''
    if (hxns_enabled() && dbuf.size <= shm_blk_size && dbuf.size >= m_size) {
        hxns_receive(m_ptr,m_size,dbuf.size,(const htp_op_desc *)(m_ptr+b_size+t_size),
                     rsp.n_ops,rsp.seq,rsp.status,rsp.miss_node_idx);
    }
''')

def dsp(s):
    if 'htp_opbatch_mem_size_ok(' not in s:
        check='    if (dbuf->size < b_size + t_size + o_size + p_size + tr_size) {'
        s=once(s,check,"""    const uint64_t req_size = (uint64_t)b_size + t_size + o_size + p_size + tr_size;
    if (dbuf->size < req_size) {""")
    s=once(s,'#include "htp-ops.h"','#include "htp-ops.h"\n#include "hxns-htp.h"')
    s=once(s,'uint32_t * diagnostics,\n                       const struct htp_vtcm_pin_bank * pin_in,',
           'uint32_t * diagnostics, struct hxns_record *hx_rec,\n                       const struct htp_vtcm_pin_bank * pin_in,')
    s=once(s,'    int status = execute_op(octx);','''    // After cache handling and VTCM remapping, before any aliased output can overwrite src1.
    if (hx_rec && !(octx->flags & HTP_OPFLAGS_STUB)) hxns_snapshot(hx_rec,octx->src[1]);
    int status = execute_op(octx);''')
    s=once(s,'    struct htp_prof_desc* pds = (struct htp_prof_desc*) m_ptr;','''    struct htp_prof_desc* pds = (struct htp_prof_desc*) m_ptr;
    const size_t hx_extra = dbuf->size - (size_t)req_size;
    uint8_t *hx_out = hx_extra && hx_extra==hxns_bytes(ops,n_ops)
        ? (uint8_t*)dbuf->ptr+(size_t)req_size : NULL;''')
    s=once(s,'        op_status = proc_op_req(octx, bufs, n_bufs, tens, n_tens, i, &ops[i], &diagnostics,','''        struct hxns_record hx_tmp;
        struct hxns_record *hx_rec = NULL;
        if (hx_out && ctx->mdev.count<=1 && hxns_tagged(&ops[i])) {
            memset(&hx_tmp,0,sizeof(hx_tmp));
            hx_tmp.seq=req->seq;
            hx_tmp.index=i;
            hx_tmp.layer=ops[i].pad[1];
            hx_rec=&hx_tmp;
        }
        op_status = proc_op_req(octx, bufs, n_bufs, tens, n_tens, i, &ops[i], &diagnostics, hx_rec,''')
    s=once(s,'        executed_ops = i + 1;','''        executed_ops = i + 1;
        if (hx_rec) {
            if (op_status==HTP_STATUS_OK) memcpy(hx_out,hx_rec,sizeof(*hx_rec));
            hx_out+=sizeof(*hx_rec);
        }''')
    return once(s,'    err = dspqueue_write(queue, 0, 1, &write_dbuf, sizeof(rsp), (const uint8_t *) &rsp, DSPQUEUE_TIMEOUT_NONE);',
                '''    if (hx_extra) write_dbuf.flags |= DSPQUEUE_BUFFER_FLAG_FLUSH_SENDER | DSPQUEUE_BUFFER_FLAG_INVALIDATE_RECIPIENT;
    err = dspqueue_write(queue, 0, 1, &write_dbuf, sizeof(rsp), (const uint8_t *) &rsp, DSPQUEUE_TIMEOUT_NONE);''')

def abi(s):
    m=re.search(r'^#define HTP_IFACE_ABI_VERSION ([789])$',s,re.M)
    if not m:raise ValueError('unsupported HTP interface')
    return once(s,m[0],f'#define HTP_IFACE_ABI_VERSION 0x4858000{m[1]}u // HXNS diagnostic pair only')

def build(root):
    folder=root/PREFIX
    binary=(folder/'htp/binary-ops.h').read_text(encoding='utf-8')
    for name,value in [('WEIGHTED_SUM',3),('WEIGHTED_SUM_SHEXP',5)]:
        if not re.search(r'#define\s+HTP_BINARY_VARIANT_'+name+r'\s+'+str(value)+r'\b',binary):
            raise ValueError('unsupported fusion ABI')
    # Do not rely on optional callback naming (diagnostics can be built out).
    path='src/llama-graph.cpp'
    old=(root/path).read_text(encoding='utf-8')
    new=old
    for tensor in ('wsum','cur','experts'):
        mark=f'cb({tensor}, "ffn_moe_weighted", il);'
        new=once(new,mark,mark+f"""
        if (arch==LLM_ARCH_QWEN4EXP) {{
            const char *hx_flag=getenv("HEXORA_HTP_WEIGHTS");
            if (hx_flag && !strcmp(hx_flag,"1")) ggml_format_name({tensor},"ffn_moe_weighted-%d",il);
        }}""")
    out=list(difflib.unified_diff(old.splitlines(True),new.splitlines(True),'a/'+path,'b/'+path))
    path='src/llama-context.cpp'
    old=(root/path).read_text(encoding='utf-8')
    anchor='    bool streaming = false;\n    if (kv_streaming_now && mctx) {'
    new=once(old,anchor,r"""    // No diagnostic callback may coexist with the DSP weight oracle.
    const char *hx_weights=getenv("HEXORA_HTP_WEIGHTS");
    if (hx_weights && !strcmp(hx_weights,"1") && (active_cb || (kv_streaming_now && mctx))) {
        LLAMA_LOG_ERROR("HXNS_HTP_ERROR conflicting eval callback or streaming\n");
        if (moe_slots) moe_slots->cancel_first_layer_prefetch();
        if (elastic_compute_grown) shrink_elastic_compute("hxns_callback", true);
        ret=GGML_STATUS_FAILED;
        return nullptr;
    }
"""+anchor)
    out.extend(difflib.unified_diff(old.splitlines(True),new.splitlines(True),'a/'+path,'b/'+path))
    files=[('htp/htp-ops.h',abi),('htp/hxns-htp.h',None),('htp/main.c',dsp)]
    if (folder/'ggml-hexagon-graph.cpp').exists():
        files.extend([('ggml-hexagon-graph.cpp',graph),('ggml-hexagon-session.cpp',session)])
    else:
        files.append(('ggml-hexagon.cpp',lambda s:session(graph(s))))
    for path,fn in files:
        p=folder/path
        if not fn and p.exists():raise ValueError('already present')
        old=p.read_text(encoding='utf-8') if fn else ''
        new=fn(old) if fn else Path(__file__).with_name('hxns-htp.h').read_text(encoding='utf-8')
        out.extend(difflib.unified_diff(old.splitlines(True),new.splitlines(True),
                   'a/'+PREFIX+path if fn else '/dev/null','b/'+PREFIX+path))
    return ''.join(out)

if __name__=='__main__':
    patch=build(Path(sys.argv[1]))
    with open(sys.argv[2],'x',encoding='utf-8',newline='') as f:f.write(patch)
