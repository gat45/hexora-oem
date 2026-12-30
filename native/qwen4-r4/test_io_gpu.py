from io_gpu import summarize
lines=['q4io-round schema=1 apk_sha=test round=1 kind=decode layers=40 direct_ok=3 direct_fallback=1 copy_bytes=8']
for r in range(2):
    lines.extend([f'HX47 cache epoch=1 capacity=32 hits=1 misses=1 row={r}',
                  f'HX47 joined layer=0 epoch=1 complete_us={95+10*r} htp_window_end_us=100 wait_us={6+r} row={r} rows=2'])
s=summarize(lines)
assert s['join_inclusive_us']==7 and s['gpu_finish_after_htp_us']==5 and s['gpu_hit_pct']==50
assert s['decode']['direct_success_pct']==75
for bad in (lines[:-1],lines+lines,lines+['HX40 READ_A'],[lines[0].replace('40','39')]):
    try:summarize(bad)
    except ValueError:continue
    raise AssertionError('false pass')
print('PASS IO counters and inclusive join deduplication')
