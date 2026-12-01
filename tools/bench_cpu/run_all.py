"""Every model x core cap x limits, one process each.

  python -B run_all.py --checkout ../lastbook-547 --data /path/to/LastbookData [--model FILE.gguf ...]
Without --model, only the model the app ships. Writes results/<commit of the checkout>/ and run_all.log beside this file,
and skips a run whose result file says it finished, so it can be started again after a stop.
"""
import argparse
import os
import sys
import time
from pathlib import Path

import checkout
from harness import is_complete, mark_incomplete, read_result, run_one

HERE = Path(__file__).resolve().parent
TIMEOUT = {'default': 60 * 60, 'open': 3 * 60 * 60}     # a run that hangs past this is killed and recorded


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
                prev = read_result(out)
                if prev is not None and prev.get('checkout_commit') != commit:
                    say(f're-run {name}: result was for {prev.get("checkout_commit")!r}, not {commit}')
                elif is_complete(prev, commit):
                    say(f'skip {name}: already finished')
                    continue
                results.mkdir(parents=True, exist_ok=True)
                out.unlink(missing_ok=True)      # so that what is there afterwards is from this attempt
                say(f'start {name}')
                t = time.monotonic()
                outcome = run_one([sys.executable, '-B', str(HERE / 'bench_one.py'), '--checkout', str(folder), '--data', data,
                                   '--model', model, '--cap', cap, '--limits', lim, '--expect-commit', commit,
                                   '--out', str(out)], out.with_suffix('.log'), TIMEOUT[lim])
                say(f'end {name}: {outcome.describe()} after {time.monotonic() - t:.0f} s')
                if not outcome.finished:
                    mark_incomplete(out, outcome, {'checkout_commit': commit, 'model': model, 'cap': cap, 'limits': lim})
                if outcome.must_stop:
                    if outcome.leftover.dirty:
                        say('stopping: may still be running: ' + ', '.join(str(i) for i in outcome.leftover.issues))
                        log.close()
                        sys.exit('Check those processes are gone, then start run_all.py again.')
                    say('stopping: that run failed')
                    log.close()
                    sys.exit(f'Read {out.with_suffix(".log")}, fix the cause, then start run_all.py again.')
                time.sleep(20)      # memory given back before the next model loads
    say('all runs done')
    log.close()


if __name__ == '__main__':
    main()
