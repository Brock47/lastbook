"""Every model x core cap x limits, one process each.

  python -B run_all.py --checkout ../lastbook-547 --data /path/to/LastbookData [--model FILE.gguf ...]
Without --model, only the model the app ships. Writes results/<commit of the checkout>/ and run_all.log beside this file,
and skips a run whose result file says it finished, so it can be started again after a stop.
"""
import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import checkout

HERE = Path(__file__).resolve().parent
TIMEOUT = {'default': 60 * 60, 'open': 3 * 60 * 60}     # a run that hangs past this is killed and recorded


def kill_tree(child):
    """Stops one benchmark process and what it started (its runner), and nothing else. Returns what may still be
    running, as 'pid: reason' strings. The benchmark itself is stopped even when its children cannot be listed."""
    import psutil
    left = []
    try:
        below = psutil.Process(child.pid).children(recursive=True)      # listed before anything is killed
    except psutil.Error as e:
        below = []
        left.append(f'{child.pid}: could not list what it started: {e}')
    for p in below:
        try:
            p.kill()
        except psutil.NoSuchProcess:
            pass
        except psutil.Error as e:
            left.append(f'{p.pid}: {e}')
    try:
        child.kill()
        child.wait(timeout=10)
    except (OSError, subprocess.TimeoutExpired) as e:
        left.append(f'{child.pid}: {e}')
    return left


def run_one(command, out_log, timeout):
    """(exit code or 'timeout', what may still be running) for one run."""
    with open(out_log, 'w', encoding='utf-8') as f:
        child = subprocess.Popen(command, stdout=f, stderr=subprocess.STDOUT, env=dict(os.environ, PYTHONUTF8='1'))
        try:
            return child.wait(timeout=timeout), []
        except subprocess.TimeoutExpired:
            return 'timeout', kill_tree(child)
        except BaseException:      # Ctrl+C: do not leave a model loaded
            left = kill_tree(child)
            if left:
                print('may still be running: ' + ', '.join(left), flush=True)
            raise


def keep_retryable(out, code):
    """bench_one.py says 'finished' before it shuts the model down. A run that then fails or hangs would be skipped
    next time, so take the mark away and keep what was measured, with how the run ended."""
    try:
        record = json.loads(out.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return      # nothing that would be read as finished
    record.pop('finished', None)
    record['exit'] = code
    out.write_text(json.dumps(record, indent=1, ensure_ascii=False), encoding='utf-8')


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--checkout', required=True)
    p.add_argument('--data', default=os.environ.get('LASTBOOK_DATA'), required=not os.environ.get('LASTBOOK_DATA'))
    p.add_argument('--model', action='append', help='file name under DATA/models; repeat for more than one')
    a = p.parse_args()
    folder = Path(a.checkout).resolve()
    data = str(Path(a.data).resolve())
    commit = checkout.commit(folder)
    if not commit:
        sys.exit(f'{folder} is not a git checkout, so its results could not be told apart from another version\'s.')
    results = HERE / 'results' / commit
    log = open(HERE / 'run_all.log', 'a', encoding='utf-8')
    if os.name == 'nt':     # no idle sleep while this runs; Windows drops the request when the process ends
        import ctypes
        ctypes.windll.kernel32.SetThreadExecutionState(0x80000000 | 0x00000001)   # ES_CONTINUOUS | ES_SYSTEM_REQUIRED

    def say(s):
        line = time.strftime('%H:%M:%S ') + s
        print(line, flush=True)
        log.write(line + '\n')
        log.flush()

    for model in a.model or ['gemma-4-26B-A4B-it-UD-Q4_K_M.gguf']:
        short = model.split('-it')[0].replace('gemma-4-', '').lower()
        for cap in ('full', 'half'):
            for lim in ('default', 'open'):
                out = results / f'{short}-{cap}-{lim}.json'
                name = f'{commit}/{out.name}'
                try:
                    prev = json.loads(out.read_text(encoding='utf-8'))
                    if prev.get('checkout_commit') != commit:
                        say(f're-run {name}: result was for {prev.get("checkout_commit")!r}, not {commit}')
                    elif prev.get('finished'):
                        say(f'skip {name}: already finished')
                        continue
                except (OSError, ValueError):
                    pass
                results.mkdir(parents=True, exist_ok=True)
                say(f'start {name}')
                t = time.monotonic()
                code, left = run_one([sys.executable, '-B', str(HERE / 'bench_one.py'), '--checkout', str(folder), '--data', data,
                                      '--model', model, '--cap', cap, '--limits', lim, '--expect-commit', commit,
                                      '--out', str(out)], out.with_suffix('.log'), TIMEOUT[lim])
                say(f'end {name}: exit {code} after {time.monotonic() - t:.0f} s')
                if code != 0:
                    keep_retryable(out, code)
                if left:      # a model still loaded would skew every later figure
                    say('stopping: may still be running: ' + ', '.join(left))
                    log.close()
                    sys.exit('Check those processes are gone, then start run_all.py again.')
                if code not in (0, 'timeout'):      # whatever broke this run would likely break the rest
                    say('stopping: that run failed')
                    log.close()
                    sys.exit(f'Read {out.with_suffix(".log")}, fix the cause, then start run_all.py again.')
                time.sleep(20)      # memory given back before the next model loads
    say('all runs done')
    log.close()


if __name__ == '__main__':
    main()
