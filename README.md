# whereitbroke

Point it at recorded agent runs. It tells you which step broke, and why.

Built for the [Future AGI Hacks](https://spaces.geekroom.co.in/hackathons/future-agi-hacks) TrajectDB track. Work in progress: started 1 January 2027, nothing was built before that date.

## What it does

An agent run is a long list of model calls and tool calls. When the final answer is wrong, someone has to scroll through all of them to find the step that went wrong. `whereitbroke` loads the runs into [TrajectDB](https://github.com/future-agi/trajectdb), queries them back, and points at the broken steps.

It looks for:

| Finding | Meaning |
| --- | --- |
| `bad_tool_call` | a tool was called in a way it does not accept |
| `repeated_failed_call` | the same failure again, with nothing changed |
| `repeated_call` | the same call with the same result as before |
| `broken_code_or_format` | the step's output could not be parsed or run |
| `tool_or_service_failure`, `model_service_failure` | the tool or model provider failed, not the agent |
| `missing_required_marker` | the prompt asked for a marker and the answer lacks it |
| `claim_without_evidence` | "I have verified…" before any tool returned anything |

## Setup

You need Python 3.10 or newer (no packages to install) and TrajectDB 1.14.2 from its [releases page](https://github.com/future-agi/trajectdb/releases).

```bash
trajectdb serve --data ./data --bind 127.0.0.1:4318
```

In a second terminal:

```bash
git clone https://github.com/bottest262/whereitbroke && cd whereitbroke
python -m whereitbroke load examples --project demo
python -m whereitbroke find --project demo
```

`examples/` holds two small hand-written runs, one good and one broken. `load` also takes your own file or folder: OpenTelemetry JSON (OTLP), OpenInference spans, TrajectDB span batches, or JSONL. Set `TRAJECTDB_URL` and `TRAJECTDB_API_KEY` if your server is elsewhere.

`python tests/test_examples.py` runs the checks without a server.

## How it avoids making things up

No language model takes part in the detection. Every finding comes from a rule, names one recorded step, and quotes the message or text that triggered it. If no rule fires, it says so.

## How accurate is it?

Measured on [TRAIL](https://github.com/patronus-ai/trail-benchmark) (MIT licence): 148 real agent runs in which people marked 841 errors. Rules are tuned on one half only.

| First version, 1 January 2027 | Precision | Recall |
| --- | --- | --- |
| tuning half (79 runs) | 0.36 | 0.31 |
| held-out half (69 runs) | 0.32 | 0.27 |

A randomly chosen model or tool step carries a label about 0.22 of the time, so this is a start and not yet good. The weakest rule is `missing_required_marker` (0.16 to 0.20 precision); the strongest on the held-out half is `bad_tool_call` (0.83).

To repeat the measurement:

```bash
git clone https://github.com/patronus-ai/trail-benchmark
python -m whereitbroke load "trail-benchmark/benchmarking/data/GAIA" --project trail_gaia
python -m whereitbroke load "trail-benchmark/benchmarking/data/SWE Bench" --project trail_swe
python tests/trail_score.py trail-benchmark/benchmarking dev
```

## Who made this

Team Night Shift. The code was written by Claude, an AI, working for the team's one human member.
