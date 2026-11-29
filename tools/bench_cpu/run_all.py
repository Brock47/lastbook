"""Every model x core cap x limits, one process each.

  python -B run_all.py --checkout ../lastbook-547 --data /path/to/LastbookData [--model FILE.gguf ...]
Without --model, only the model the app ships. Writes results/ and run_all.log beside this file, and skips a run whose
result file says it finished, so it can be started again after a stop.
"""
import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
p = argparse.ArgumentParser()
p.add_argument('--checkout', required=True)
p.add_argument('--data', default=os.environ.get('LASTBOOK_DATA'), required=not os.environ.get('LASTBOOK_DATA'))
p.add_argument('--model', action='append', help='file name under DATA/models; repeat for more than one')
a = p.parse_args()
CHECKOUT = Path(a.checkout).resolve().as_posix()
DATA = str(Path(a.data).resolve())
RUNS = [(m, cap, lim) for m in a.model or ['gemma-4-26B-A4B-it-UD-Q4_K_M.gguf']
        for cap in ('full', 'half') for lim in ('default', 'open')]
TIMEOUT = {'default': 60 * 60, 'open': 3 * 60 * 60}     # a run that hangs past this is killed and recorded
log = open(HERE / 'run_all.log', 'a', encoding='utf-8')
if os.name == 'nt':     # no idle sleep while this runs; Windows drops the request when the process ends
    import ctypes
    ctypes.windll.kernel32.SetThreadExecutionState(0x80000000 | 0x00000001)   # ES_CONTINUOUS | ES_SYSTEM_REQUIRED


def say(s):
    line = time.strftime('%H:%M:%S ') + s
    print(line, flush=True)
    log.write(line + '\n')
    log.flush()


for model, cap, lim in RUNS:
    short = model.split('-it')[0].replace('gemma-4-', '').lower()
    out = HERE / 'results' / f'{short}-{cap}-{lim}.json'
    try:
        if json.loads(out.read_text(encoding='utf-8')).get('finished'):
            say(f'skip {out.name}: already finished')
            continue
    except (OSError, ValueError):
        pass
    out.parent.mkdir(parents=True, exist_ok=True)
    say(f'start {out.name}')
    t = time.monotonic()
    with open(out.with_suffix('.log'), 'w', encoding='utf-8') as f:
        try:
            r = subprocess.run([sys.executable, '-B', str(HERE / 'bench_one.py'), '--checkout', CHECKOUT, '--data', DATA,
                                '--model', model, '--cap', cap, '--limits', lim, '--out', str(out)],
                               stdout=f, stderr=subprocess.STDOUT, timeout=TIMEOUT[lim], env=dict(os.environ, PYTHONUTF8='1'))
            code = r.returncode
        except subprocess.TimeoutExpired:
            code = 'timeout'
            import psutil     # only the test checkout's runner, never another Lastbook's
            for p in psutil.process_iter(['exe']):
                if (p.info['exe'] or '').replace('\\', '/').lower().startswith(CHECKOUT.lower()):
                    p.kill()
    say(f'end {out.name}: exit {code} after {time.monotonic() - t:.0f} s')
    time.sleep(20)      # memory given back before the next model loads
say('all runs done')
