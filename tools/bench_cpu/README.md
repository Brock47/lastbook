# Local AI on the CPU only: time-limit benchmark

Measures how long a Chat question takes without a GPU, against the time limits proposed in
[#547](https://github.com/Immortal-Protocols/lastbook/pull/547). A development tool; the app does not use it.

## Files

| file | what it does |
| --- | --- |
| `bench_one.py` | one process: one model, one core cap, one set of limits; writes every event and phase timing to JSON |
| `run_all.py` | the four runs (two core caps, two sets of limits) for each model, one after another |
| `summarize.py` | `results/*.json` to one Markdown table |
| `test_models.patch` | test-only change to `llm_local.py`; never to be merged |
| `results-2026-11-29.md` | the full table from the run below |

## Method

1. Check out #547 in a second folder and apply the patch there:
   `git -C /path/to/checkout apply /path/to/tools/bench_cpu/test_models.patch`. It applies to `ec68630` and `6ed920e`. It lets the benchmark set the runner's threads and keep `state.json` out of the
   data folder. It also lets another Gemma 4 file be loaded, without the SHA-256 check and without the empty thought
   channel. With the shipped 26B file, only the threads and the `state.json` location change.
2. Build the runner in that checkout (`packaging/llm`), then remove `ggml-vulkan.dll` so llama.cpp places everything in
   computer memory.
3. Have a data folder with a library and the model under `models/`. Install `psutil`.
4. Close other programs, then:

       python -B run_all.py --checkout /path/to/checkout --data /path/to/LastbookData
       python -B summarize.py > results.md

Core caps (written for an 8-core, 16-thread CPU): `full` is every core with 8 threads, `half` is the first 8 logical
CPUs (4 cores) with 4 threads.

Limits: `default` leaves the app's own. `open` raises the chat, round, prompt, token, first-wait and next-wait limits so
far that they cannot trigger, to see how long the answer needs.

Questions asked (text in `bench_one.py`), through `assistant.chat()`, so search, prompt building and the runner are the
app's own:

- `default`: a short question (includes the model load), a long first-aid question, Stop 5 s into reading a third
  question, then the short question again.
- `open`: the long question (includes the model load), then a follow-up. The follow-up carries only the first 300
  characters of the first answer.

A memory guard kills the runner when free memory drops under 0.3 GB (`--min-free-gb`), and the result file says so.

## Run of 2026-11-29

`ec68630` (its `llm_local.py`, `assistant.py` and `packaging/llm` are the same at `6ed920e`), runner built from that
source with llama.cpp b12032. Ryzen 7 5800X3D, 32 GB, Windows 10, nothing else running.

Shipped model, Gemma 4 26B A4B, turns that finished (seconds):

| cores | limits | question | prompt tokens | reading it | writing (tokens) | whole turn |
| --- | --- | --- | --- | --- | --- | --- |
| 8 | default | short, model loaded | 7,299 | 163 | 41 (307) | 205 |
| 8 | open | long, includes load | 4,717 | 118 | 127 (937) | 254 |
| 4 | default | short, includes load | 7,299 | 219 | 51 (344) | 278 |
| 4 | default | short, model loaded | 7,299 | 210 | 41 (301) | 251 |
| 4 | open | long, includes load | 4,717 | 137 | 118 (915) | 264 |

- The runner reported 7.0 to 7.7 s to load the model. A load from a cold disk was **not** measured.
- Stop during prompt reading ended the turn 0.05 s (8 cores) and 0.12 s (4 cores) after it was pressed.
- Five other 26B turns did not finish; each matches a memory guard kill. The runner held about 24 GB.
- E2B and E4B rows are in `results-2026-11-29.md`. They needed the unchecked-model part of the patch.

## Limits of these numbers

- One computer with a fast desktop CPU, one run of each combination.
- Prompt size depends on the library installed.
- Lastbook 1.1.20 was not measured. These scripts use #547's phase events and settings.
