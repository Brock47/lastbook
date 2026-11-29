"""Turns results/*.json into one Markdown table: python -B summarize.py > SUMMARY.md"""
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
rows = ['| model | cores | limits | turn | total s | ended | prompt tokens | read question s | wrote s | tokens out | Stop to end s | runner kept | runner peak GB | min free GB |',
        '| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |']
for f in sorted(HERE.glob('results/*.json')):
    if f.name.endswith('.state.json'):
        continue
    r = json.loads(f.read_text(encoding='utf-8'))
    model = r['model'].split('-it')[0].replace('gemma-4-', '')
    cores = '8 (8 thr)' if r['cap'] == 'full' else '4 (4 thr)'
    if r.get('error') or not r.get('turns'):
        rows.append(f"| {model} | {cores} | {r['limits']} | — | — | {r.get('error', 'no turns')} | | | | | | | | |")
        continue
    for t in r['turns']:
        rt = [e for e in t['events'] if e.get('type') == 'runtime']
        n_prompt = sum(e.get('n_prompt') or 0 for e in rt if e.get('phase') in ('complete', 'cancelled', 'incomplete'))
        prompt_ms = sum(e.get('prompt_ms') or 0 for e in rt if e.get('phase') in ('complete', 'cancelled', 'incomplete'))
        gen_ms = sum(e.get('gen_ms') or 0 for e in rt if e.get('phase') in ('complete', 'cancelled', 'incomplete'))
        n_gen = sum(e.get('n_gen') or 0 for e in rt if e.get('phase') in ('complete', 'cancelled', 'incomplete'))
        end = t.get('ended_with') or {}
        ended = end.get('type', '?')
        if ended == 'error':
            ended += f" ({end.get('reason') or end.get('error')})"
        if end.get('incomplete'):
            ended += f" [incomplete: {end['incomplete']}]"
        if t.get('exception'):
            ended += f" EXC {t['exception'][:60]}"
        kept = '—' if t['runner_pid_before'] is None else ('yes' if t['runner_pid_after'] == t['runner_pid_before'] else 'no')
        rows.append(f"| {model} | {cores} | {r['limits']} | {t['label']} | {t['total_s']} | {ended} | {n_prompt or ''} | "
                    f"{prompt_ms / 1000:.0f} | {gen_ms / 1000:.0f} | {n_gen or ''} | {t['stop_to_end_s'] or ''} | {kept} | "
                    f"{t['runner_peak_rss_gb']} | {t['min_available_gb']} |")
    if r.get('memory_abort'):
        rows.append(f"| {model} | {cores} | {r['limits']} | MEMORY ABORT: runner killed, free memory under the floor | | | | | | | | | | |")
print('\n'.join(rows))
