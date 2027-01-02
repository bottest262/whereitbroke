# whereitbroke

Point it at recorded agent runs. It tells you which step broke, and why.

Built for the [Future AGI Hacks](https://spaces.geekroom.co.in/hackathons/future-agi-hacks) TrajectDB track. Work in progress: started 1 January 2027, nothing was built before that date.

## What it does

An agent run is a long list of model calls and tool calls. When the final answer is wrong, someone has to scroll through all of them to find the step that went wrong. `whereitbroke` loads the runs into [TrajectDB](https://github.com/future-agi/trajectdb), queries them back, and names the one step to look at first, with the recorded text behind it and the other findings in that run.

It looks for:

| Finding | Meaning |
| --- | --- |
| `bad_tool_call` | a tool was called in a way it does not accept |
| `repeated_failed_call` | the same failure again, with nothing changed |
| `repeated_call` | the same call with the same result as before |
| `broken_code_or_format` | the step's output could not be parsed or run |
| `tool_or_service_failure`, `model_service_failure` | the tool or model provider failed, not the agent |
| `missing_required_marker` | the prompt asked for a marker, other steps wrote it, this one did not |
| `answered_without_looking` | a final answer, although none of the agent's tools returned anything |
| `answered_after_failure` | a final answer straight after a look-up that failed, with nothing usable in between |
| `announced_but_not_called` | talks about using a tool, but the code never calls it |
| `asked_for_something_missing` | the request could not return anything (no results, no such file) |
| `made_up_value` | a call used an id or code that nothing in the run had mentioned before |
| `claim_without_evidence` | "I have verified…" before any tool returned anything |

## Comparing a bad run with good ones

If the same task has also gone right, `compare` shows where the bad run left the good ones. Wording and extra look-ups differ between any two runs, so it ignores them and compares what each run *did*: the calls that changed something, and the facts it reported back. TrajectDB's `DIFF TRAJECTORIES` lines up the shared beginning.

This is a real run from tau-bench, where a shop agent was asked to move all orders to the customer's address in Washington DC:

```text
Step 12: modify_pending_order_address did something no good run did.
The model decided on it at step 11.
  address1: this run used 271 sunset drive; the closest good run used 565 maple drive
  zip: this run used 20001; the closest good run used 20307
  271 sunset drive first appears at step 10 (came back from get_order_details)
  20001 appears nowhere in the run before that step, so the model supplied it itself
```

The agent took the street of an address in Dallas, changed the city to Washington, and filled in a ZIP code that no tool had returned.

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
python -m whereitbroke report --project demo --out report.html
python -m whereitbroke compare --project demo --bad b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2 --good a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1
```

`find` prints the findings (`--json` for other programs). `report` writes one HTML page that opens without a server. `compare` takes one bad run and one or more good runs of the same task; add `--out compare.html` for a page that shows both runs side by side, with the recorded text each wrong value came from.

`examples/` holds two small hand-written runs, one good and one broken. `load` also takes your own file or folder: OpenTelemetry JSON (OTLP), OpenInference spans, TrajectDB span batches, or JSONL. Set `TRAJECTDB_URL` and `TRAJECTDB_API_KEY` if your server is elsewhere.

`python tests/test_examples.py` runs the checks without a server.

### With a language model (optional)

`investigate` asks a model about each action that changed something: does it match what the customer and the tools had said? It works with any server that speaks the OpenAI chat format. The scores below come from gpt-oss-20b (Apache-2.0) on [llama.cpp](https://github.com/ggml-org/llama.cpp), on a laptop with a 4 GB graphics card, where one run takes one to several minutes.

```bash
llama-server -m gpt-oss-20b-mxfp4.gguf -ngl 99 -ncmoe 22 -c 10240 --jinja --port 8080
WIB_THINK=medium python -m whereitbroke investigate --project demo --trace b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2
```

`WIB_LLM_URL`, `WIB_LLM_MODEL` and `WIB_LLM_KEY` point it at another server.

## How it avoids making things up

`find` and `compare` use no language model. Every finding there comes from a rule, names one recorded step, and quotes the message or text that triggered it. If no rule fires, it says so. Only `investigate` asks a model, and its output should be read as a pointer to a step to check, not as proof.

## How accurate is it?

Measured on [TRAIL](https://github.com/patronus-ai/trail-benchmark) (MIT licence): 148 real agent runs in which people marked 841 errors. Rules are tuned on one half only.

| Version | Half | Precision | Recall |
| --- | --- | --- | --- |
| first, 1 January 2027 | tuning (79 runs) | 0.36 | 0.31 |
| | held out (69 runs) | 0.32 | 0.27 |
| second, 1 January 2027 | tuning | 0.57 | 0.41 |
| | held out | 0.50 | 0.33 |
| third, 1 January 2027 | tuning | 0.57 | 0.42 |
| | held out | 0.51 | 0.35 |

A randomly chosen model or tool step carries a label about 0.22 of the time. So half of what it reports on unseen runs matches a human label, and it still misses two thirds of the labelled steps. On the held-out half the strongest of the larger rules is `bad_tool_call` (0.83) and the weakest are `tool_or_service_failure` (0 of 8) and `asked_for_something_missing` (0.22).

The more useful question is whether the **one step it names** is a step that people marked:

| Half | Any label | Random step | Serious label | Random step |
| --- | --- | --- | --- | --- |
| tuning (77 labelled runs) | 0.73 | 0.31 | 0.55 | 0.13 |
| held out (67 labelled runs) | 0.60 | 0.29 | 0.42 | 0.13 |

"Serious" means the people who labelled the run gave the error a high impact. In 5 of the 67 held-out runs no rule fires, and those count as misses.

### Comparing with good runs

Measured on the repeated runs that [tau-bench](https://github.com/sierra-research/tau-bench) publishes (MIT licence): shop and airline agents, 4 or 8 tries per task, each marked pass or fail. The answer key is the task's own list of required actions. `compare` never sees it; it only gets the passing runs of the same task. The rules were tuned on the GPT-4o runs and then scored on the Claude 3.5 Sonnet runs. Both sets cover the same tasks, so the held-out set is new runs, not new tasks.

| What went wrong | Tuning runs | Found | Held-out runs | Found |
| --- | --- | --- | --- | --- |
| did something the task did not ask for | 74 | 1.00 | 215 | 0.97 |
| left out a required action | 66 | 0.86 | 126 | 0.90 |
| right actions, but did not tell the customer something | 14 | 0.50 | 22 | 0.59 |
| all failing runs | 154 | 0.90 | 363 | 0.92 |

Many of these runs change something only once, which makes the first row easier than it looks: always naming the last action already scores 0.66 on the held-out runs. In the 99 held-out runs with two or more actions, that guess scores 0.26 and `compare` scores 0.94.

False alarms: when a passing run is compared with the other passing runs, `compare` correctly reports nothing in 0.89 of 808 held-out cases. Most of the rest are facts that one run mentioned and another did not. It needs at least one good run of the same task; without one, use `find`.

### Checking each action with `investigate`

`investigate` asks a model whether each action matches what the customer and the tools had said. To score it we need runs where the one mistake is known, so `tests/seeded_score.py` makes them. It takes tau-bench shop runs that **passed**, and changes one value of one action to another real value of the same kind that a tool had shown earlier in that run: another of the customer's orders, another item, another variant, another street. The same runs, untouched, count false alarms.

| gpt-oss-20b on a laptop, medium reasoning | GPT-4o runs (used while writing the prompt) | Claude 3.5 Sonnet runs (held out) | 20 more held-out tasks, after the fix below |
| --- | --- | --- | --- |
| one planted mistake: named the right step | 20 of 20 | 18 of 20 | 19 of 20 |
| one planted mistake: also blamed a correct step | 1 of 20 | 0 of 20 | 0 of 20 |
| untouched run: reported nothing | 19 of 20 | 19 of 20 | 20 of 20 |

What this does not show: 20 runs per column is a small sample, and the planted mistakes are wrong values, not missing steps or wrong decisions. All columns cover the same shop and the same kind of tasks. In the second column, one of the 18 may be luck: in that task the model blamed the same step in the untouched run too. That false alarm was our fault, not the model's: the item sat in two of the customer's orders, and the lookup showed the wrong one as evidence. It is fixed since. The second column stays as it was measured; the third one uses 20 tasks that had not been scored before.

### To repeat the measurements

```bash
git clone https://github.com/patronus-ai/trail-benchmark
python -m whereitbroke load "trail-benchmark/benchmarking/data/GAIA" --project trail_gaia
python -m whereitbroke load "trail-benchmark/benchmarking/data/SWE Bench" --project trail_swe
python tests/trail_score.py trail-benchmark/benchmarking dev   # or: test

git clone https://github.com/sierra-research/tau-bench
python tests/tau_score.py tau-bench/historical_trajectories/sonnet-35-new-retail.json tau-bench/historical_trajectories/sonnet-35-new-airline.json
python tests/seeded_score.py tau-bench/historical_trajectories/sonnet-35-new-retail.json --n 20 --seed 2 --out first.json   # needs a model, see Setup
python tests/seeded_score.py tau-bench/historical_trajectories/sonnet-35-new-retail.json --n 20 --seed 3 --skip first.json
```

### Is the quoted evidence really in the records?

Every check by `investigate` quotes what a record shows. `tests/evidence_eval.py` scores those quotes with Future AGI's [Agent Learning Kit](https://pypi.org/project/agent-learning-kit/): how far do the looked-up records support them? As a control, the same quotes are scored against the records of an action in another run.

| Judge | Quotes | Own records | Records of another run | Own scores higher |
| --- | --- | --- | --- | --- |
| the kit's small entailment model | 40 single quotes | 0.83 | 0.78 | 0.05 |
| gpt-oss-20b through the kit, our judge prompt | 20 actions | 0.72 | 0.03 | 0.85 |

The first row looks better and is worthless: it gives wrong records nearly the same score. The second one can tell them apart. It has limits too: 20 actions from the held-out runs is a small sample, and the judge is the same model that wrote the quotes.

The low scores led to a fix. For an address change the model often just repeated the new address, without saying where it came from, so a reader could not check it. Now the program itself adds where each value was found ("found in: step 5 get_user_details"), taken from the lookup and not from the model. On the 40 held-out runs (20 with a planted mistake, 20 untouched) it can do so for 257 of 259 checks. The scores above were measured before this change.

## Who made this

Team Night Shift. The code was written by Claude, an AI, working for the team's one human member.
