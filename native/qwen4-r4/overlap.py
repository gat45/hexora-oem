"""One process/log. Host intervals only, never GPU or DSP event timestamps."""
import json
import re
import statistics
import sys


def require(ok, message):
    if not ok:
        raise ValueError(message)


def summarize(lines):
    epochs = []
    pending = None
    last = None
    for line in lines:
        match = re.search(r'\bHX47 (kick|joined) ', line)
        if not match:
            continue
        fields = dict(re.findall(r'(\w+)=(\d+)(?=\s|$)', line[match.end():]))

        def values(keys):
            return [int(fields[k]) for k in keys.split()]

        epoch, = values('epoch')
        if match[1] == 'kick':
            require(pending is None and epoch > 0 and (last is None or epoch == last+1), 'kick sequence')
            early, begin, post, left, right, ready = values(
                'early begin_us post_us map_begin_us map_end_us htp_window_start_us')
            require(early in (0, 1) and begin <= post <= ready, 'kick clock')
            if early:
                require(post <= left <= right <= ready, 'early map clock')
            else:
                require(left == right == 0 or begin <= left <= right <= post, 'map clock')
            pending = epoch
            previous = post
            mapped = window = submitted = 0
            count = 0
            continue
        require(pending == epoch, 'unpaired join')
        row, rows, worker, submit, end, join, wait = values(
            'row rows worker_us submit_us complete_us htp_window_end_us wait_us')
        require(row == count and row < rows <= 2, 'row sequence')
        if not row:
            header = rows, join, wait
        require(header == (rows, join, wait) and ready <= join, 'inconsistent join')
        require(previous <= worker <= submit <= end, 'worker clock')
        previous = end
        mapped += max(0, min(right, end)-max(left, worker))
        window += max(0, min(join, end)-max(ready, worker))
        submitted += max(0, min(join, end)-max(ready, submit))
        count += 1
        if count == rows:
            epochs.append(dict(rows=rows, early=early, wait_us=wait, kick_us=ready-begin,
                               job_map_us=mapped, job_window_us=window, submit_window_us=submitted))
            last, pending = epoch, None
    require(epochs and pending is None, 'incomplete trace')
    return dict(epochs=len(epochs), rows=sum(e['rows'] for e in epochs),
                early=sum(e['early'] for e in epochs),
                median_us={k[:-3]:statistics.median(e[k] for e in epochs)
                           for k in epochs[0] if k.endswith('_us')})


if __name__ == '__main__':
    with open(sys.argv[1], errors='replace') as log:
        print(json.dumps(summarize(log), indent=2))
