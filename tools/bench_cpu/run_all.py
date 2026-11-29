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
    """Stops one benchmark process and what it started (its runner), and nothing else. Returns the processes it could
    not stop, as 'pid: reason' strings, so the caller can report them."""
    import psutil
    failed = []
    try:
        parent = psutil.Process(child.pid)
        tree = parent.children(recursive=True) + [parent]      # listed before anything is killed
    except psutil.NoSuchProcess:
        return failed
    except psutil.Error as e:
        return [f'{child.pid}: list children: {e}']
    for p in tree:
        try:
            p.kill()
        except psutil.NoSuchProcess:
            pass
        except psutil.Error as e:
            failed.append(f'{p.pid}: {e}')
    try:
        child.wait(timeout=10)
    except subprocess.TimeoutExpired:
        failed.append(f'{child.pid}: still running after kill')
    except OSError as e:
        failed.append(f'{child.pid}: wait: {e}')
    return failed


def run_one(command, out_log, timeout):
    """The exit code of one run, or 'timeout' (with a note of what was left running)."""
    with open(out_log, 'w', encoding='utf-8') as f:
        child = subprocess.Popen(command, stdout=f, stderr=subprocess.STDOUT, env=dict(os.environ, PYTHONUTF8='1'))
        try:
            return child.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            failed = kill_tree(child)
            return 'timeout' if not failed else 'timeout; left: ' + ', '.join(failed)
        except BaseException:      # Ctrl+C: do not leave a model loaded
            kill_tree(child)
            raise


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
                code = run_one([sys.executable, '-B', str(HERE / 'bench_one.py'), '--checkout', str(folder), '--data', data,
                                '--model', model, '--cap', cap, '--limits', lim, '--expect-commit', commit, '--out', str(out)],
                               out.with_suffix('.log'), TIMEOUT[lim])
                say(f'end {name}: exit {code} after {time.monotonic() - t:.0f} s')
                time.sleep(20)      # memory given back before the next model loads
    say('all runs done')


if __name__ == '__main__':
    main()
