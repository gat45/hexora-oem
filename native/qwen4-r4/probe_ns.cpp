// Standalone, one process per fixed-prefix run. No server state or weight writes.
#include "llama.h"
#include <array>
#include <chrono>
#include <cmath>
#include <cstring>
#include <fstream>
#include <iostream>
#include <memory>
#include <stdexcept>
#include <vector>
#include <sys/stat.h>
#include <fcntl.h>
#include <unistd.h>
#include <sys/resource.h>
using namespace std;
using Clock=chrono::steady_clock;
static void check(bool ok,const char* why){if(!ok) throw runtime_error(why);}

// Strict little-endian subset emitted by q4.export. No implicit scale or extra targets.
static void validate(const string& path,const string& bundle,int vocab){
    ifstream f(path,ios::binary);
    auto expect=[&](const void* p,size_t n){
        string buf(n,'\0');
        check(f.read(buf.data(),n)&&!memcmp(p,buf.data(),n),"adapter header");
    };
    auto u32=[&](uint32_t x){expect(&x,4);};
    auto u64=[&](uint64_t x){expect(&x,8);};
    auto str=[&](const string& s){u64(s.size());expect(s.data(),s.size());};
    auto kv=[&](string k,string v){str(k);u32(8);str(v);};
    auto pad=[&](){while(f.tellg()%32) expect("",1);};
    check(bundle.size()==64&&bundle.find_first_not_of("0123456789abcdef")==string::npos,"bundle");
    expect("GGUF",4);u32(3);u64(2);u64(5);
    kv("general.type","adapter");kv("general.architecture","qwen4exp");
    kv("adapter.type","lora");kv("hexora.bundle_sha256",bundle);
    str("adapter.lora.alpha");u32(6);float alpha=4;expect(&alpha,4);
    str("output.weight.lora_a");u32(2);u64(2048);u64(4);u32(0);u64(0);
    str("output.weight.lora_b");u32(2);u64(4);u64(vocab);u32(0);u64(32768);
    pad();
    for(int i=0;i<4*(2048+vocab);++i){
        float x;
        check(f.read(reinterpret_cast<char*>(&x),4)&&isfinite(x),"adapter data");
    }
    pad();check(f.peek()==EOF,"trailing data");
}
static void save(const string& name,const void* ptr,size_t n){
    int fd=open(name.c_str(),O_WRONLY|O_EXCL|O_CREAT|O_CLOEXEC,0600);
    check(fd>=0,"exclusive output");
    auto p=static_cast<const char*>(ptr);
    while(n){
        ssize_t k=write(fd,p,n);
        if(k<=0){close(fd);throw runtime_error("write");}
        p+=k;n-=k;
    }
    check(close(fd)==0,"close");
}
int main(int argc,char** argv) try {
    check(argc==10 && string(argv[9])=="--no-split-v1","probe model manifest bundle adapter|- tokens width slots new_dir");
    int width=stoi(argv[6]),slots=stoi(argv[7]);
    check((width==1||width==2)&&slots>=8&&slots<=256,"width/slots");
    vector<llama_token> ids;
    ifstream in(argv[5]);string s;
    while(in>>s){
        size_t used=0;int id=stoi(s,&used);
        check(id>=0&&used==s.size()&&ids.size()<4096,"token");ids.push_back(id);
    }
    check(in.eof()&&!ids.empty(),"tokens");
    string dir=argv[8];check(mkdir(dir.c_str(),0700)==0,"fresh directory required");
    check(!getenv("HEXORA_TRACE_TOP8") && !getenv("HEXORA_R4_PATH"),"unexpected hook or adapter");
    check(setenv("HEXORA_SLOT_ORACLE","1",1)==0,"trace");
    llama_backend_init();
    llama_log_set([](ggml_log_level,const char* msg,void*){fputs(msg,stderr);},nullptr);
    auto mp=llama_model_default_params();
    mp.moe_experts_path=argv[2];mp.moe_slot_bank=slots;mp.n_gpu_layers=99;
    unique_ptr<llama_model,decltype(&llama_model_free)> m(llama_model_load_from_file(argv[1],mp),llama_model_free);
    check(bool(m),"load model");
    char arch[64]={};
    check(llama_model_meta_val_str(m.get(),"general.architecture",arch,sizeof arch)>0&&
          string(arch)=="qwen4exp"&&llama_model_n_embd(m.get())==2048,"model");
    int v=llama_vocab_n_tokens(llama_model_get_vocab(m.get()));
    check(v>1&&v<=1000000,"vocab");
    for(int id:ids)check(id<v,"token range");

    auto cp=llama_context_default_params();
    cp.n_ctx=16384;cp.n_batch=cp.n_ubatch=width;
    check(!cp.cb_eval,"unexpected scheduler callback");
    unique_ptr<llama_context,decltype(&llama_free)> ctx(llama_init_from_model(m.get(),cp),llama_free);
    check(bool(ctx),"context");
    if(string(argv[4])!="-"){
        validate(argv[4],argv[3],v);
        auto* a=llama_adapter_lora_init(m.get(),argv[4]);
        float scale=1;
        check(a&&llama_set_adapters_lora(ctx.get(),&a,1,&scale)==0,"attach");
    }
    for(size_t i=0;i<ids.size();i+=width){
        int n=min<size_t>(width,ids.size()-i);
        auto batch=llama_batch_get_one(ids.data()+i,n);
        int8_t mask[2]={1,1};batch.logits=mask;
        auto start=Clock::now();
        check(llama_decode(ctx.get(),batch)==0,"decode");
        llama_synchronize(ctx.get());
        for(int j=0;j<n;j++){
            float* z=llama_get_logits_ith(ctx.get(),j);
            check(z,"missing logits");
            for(int k=0;k<v;k++)check(isfinite(z[k]),"logits");
            save(dir+"/"+to_string(i+j)+".z",z,v*4);
        }
        auto us=chrono::duration_cast<chrono::microseconds>(Clock::now()-start).count();
        rusage ru{};check(!getrusage(RUSAGE_SELF,&ru),"rss");
        cout<<"HX4 "<<i<<" "<<n<<" "<<us<<" "<<ru.ru_maxrss<<endl;
    }
    ctx.reset();m.reset();llama_backend_free();
    return 0;
}catch(const exception& e){cerr<<e.what()<<endl;return 1;}

