# Benchmark report

TRACE 0.1.5, wheel built from commit `3dbb1ef` (wheel sha256 `c24871da…cb6f59`). Run on 23 December 2026 on one Apple silicon Mac with 16 GB of memory.
Data, scripts and raw rows: [`research/launch_benchmark/`](../research/launch_benchmark/).

## Short version

These points are about the frozen build `3dbb1ef`. See [After the fixes](#after-the-fixes) for the final one.

- TRACE is good at **recorded decisions asked about in similar words** (15/15), **decisions marked as replaced** (6/6, old one never shown) and **keeping projects apart** (0 leaks).
- TRACE is **weak at reworded questions about decisions** (10/21), at **picking up unfinished work** (2/6), and it **never stays silent**: it added memory to all 21 questions that had no answer in memory, even "hello".
- Overall retrieval is **no better than simple search** here: TRACE 59/81, BM25 62/81, MiniLM search 65/81. The intervals overlap. Simple search also used fewer tokens per question.
- In a small coding pilot, memory clearly helped: 8/12 with TRACE and 0/12 without. A plain notes file also got 8/12, and a file with the whole history got 11/12.

## After the fixes

The results below this section describe `3dbb1ef`, the build that was frozen for the test. The test found problems, and some were fixed. The final build is `6f9e576` (wheel sha256 `889567c5…3db391`).

| | First set before | First set after | Second set before | Second set after |
| --- | --: | --: | --: | --: |
| Answers found, TRACE default | 59/81 | **66/81** | 36/46 | **37/46** |
| Answers found, TRACE + MiniLM | 61/81 | **69/81** | 36/46 | **40/46** |
| Reworded decisions, default | 10/21 | **18/21** | 8/12 | **9/12** |
| Reworded decisions, MiniLM | 10/21 | **20/21** | 8/12 | **12/12** |
| Unfinished work, default | 2/6 | 1/6 | 1/6 | 1/6 |
| Text added when nothing is relevant, default | 21/21 | 18/21 | 20/20 | 18/20 |
| Reference tokens per question, median, default | 404 | 456 | 417 | 460 |

**How far to trust this**

- The first set was used to find the problems, so its "after" score is not independent.
- The second set ([`holdout.json`](../research/launch_benchmark/holdout.json), sha256 `b83a786b…aefc899`) was written before its author saw any fix. A first fix was scored on it and did badly. That result shaped the final fix, so its "after" score is not fully independent either. A new test needs new questions.
- On the second set the default gain is one question. That is within noise. The reworded-decision gain with MiniLM is the clearest result.
- TRACE now sends slightly more text per question, not less.

**What changed**

1. When space is short, recorded decisions are now picked by meaning, not only by shared words and age.
2. A message is no longer sent twice, once in the brief and once as history.
3. Greetings and acknowledgements such as "hello" or "ok great, go ahead" get nothing.
4. `trace callers` reports an unknown name as an error, and `Class.method` names work.

**What was tried and rejected**

Sending decisions only when they match the request halved the text on unrelated prompts (20/20 to 10/20 on the second set). It also dropped reworded decisions from 8/12 to 2/12. A missed decision costs more than about 280 tokens once per chat, so it was not kept. Raw rows: `results/holdout-fix1.json`.

**Still weak:** picking up unfinished work, and staying silent on unrelated requests. Decisions reversed only in chat are still shown without a "replaced" label. The coding pilot and the code structure test were not run again.

## Results for `3dbb1ef`

### Memory retrieval

A hit means every required phrase was in the text added to the prompt. It does not mean a model answered correctly.

| Area | n | TRACE default `[static]` | TRACE + MiniLM | BM25 | MiniLM search | Decisions in a notes file | Whole history in a file |
| --- | --: | --: | --: | --: | --: | --: | --: |
| Decisions, similar words | 15 | **15** | 15 | 15 | 15 | 15 | 15 |
| Decisions, reworded | 21 | **10** | 10 | 4 | 13 | 21 | 21 |
| Facts only said in chat | 18 | **14** | 15 | 17 | 16 | 0 | 18 |
| Asked later within a chat | 9 | **7** | 8 | 8 | 8 | 1 | 9 |
| Decision replaced with `--supersedes` | 6 | **6** | 6 | 6 | 6 | 6 | 6 |
| Decision reversed only in chat | 6 | **5** | 5 | 6 | 5 | 0 | 6 |
| Continue unfinished work | 6 | **2** | 2 | 6 | 2 | 0 | 6 |
| **All with an answer** | 81 | **59** | 61 | 62 | 65 | 43 | 81 |
| 95% interval | | 62–81% | 65–84% | 66–85% | 70–88% | 42–64% | 95–100% |
| Text added when nothing is relevant (lower is better) | 21 | **21** | 21 | 9 | 2 | 21 | 21 |
| Reference tokens per question, median | | **412** | 442 | 145 | 63 | 281 | 1,386 |

No memory scores 0/81 by design: no required phrase appears in a question.

95% intervals for TRACE default by area: 80–100%, 28–68%, 55–91%, 45–94%, 61–100%, 44–97%, 10–70%. Text on irrelevant questions: 85–100%.

**Keyword-only TRACE** (no word vectors, for platforms without them): 52/81. Chat facts drop to 7/18.
**Explicit search** (`trace context`, which an agent runs itself): 49/81. It is much quieter: text on 3 of 21 irrelevant questions. Reworded decisions fall to 2/21.

### Isolation

0 leaks in 18 questions about one project asked in another (95% interval 0–18%), and 0 in the other 102 questions. The projects shared one HOME folder.

### Delay added to a prompt

Hook time including process start, one at a time, 51 calls each: TRACE default 149 ms median, 166 ms p95. With MiniLM 196 and 219 ms. Keyword-only 99 and 116 ms. An earlier full run gave 157 and 295 ms for the default, so p95 varies with machine load. Retrieval results were the same in both runs.
The store is small (about 50 chat turns per project). Larger stores were not timed.

### Code structure

19 caller questions (49 call sites) and 8 definition questions. Starlette 1.11.2 and Click 8.5.1 cases were picked by a seeded random sample. Nine come from a small trap repository.

| | TRACE | Graphify 0.9.132 | grep |
| --- | --: | --: | --: |
| Call sites found | 45/49 | 47/49 | 48/49 |
| Found when "possible" matches count | 48/49 | 47/49 | 48/49 |
| Wrong rows | **0** of 45 | 2 of 49 | 50 of 98 |
| Fully correct caller answers | 16/19 (62–95%) | 16/19 (62–95%) | 0/19 |
| Definitions | 8/8 | 8/8 | 8/8 |
| Reference tokens, all caller answers | 1,231 | 956 | 1,910 |
| Median time | 80 ms | 61 ms | 5 ms |

grep also prints definitions, imports and comments, so its "wrong rows" are lines a reader must skip. Times were taken while the local model was also running, so only compare them with each other.

### Coding pilot

12 tasks that need an earlier decision, plus 3 control tasks that do not. `qwen3:8b`, one attempt, temperature 0, hidden checks.

| | Passed | 95% interval | Controls | Tokens per success, failures included |
| --- | --: | --: | --: | --: |
| No memory | 0/12 | 0–24% | 3/3 | no successes |
| **TRACE default** | **8/12** | 39–86% | 3/3 | 694 |
| TRACE + MiniLM | 7/12 | 32–81% | 3/3 | 943 |
| Decisions in a notes file | 8/12 | 39–86% | 3/3 | 647 |
| BM25 | 9/12 | 47–91% | 1/3 | 707 |
| Whole history in a file | 11/12 | 65–99% | 3/3 | 1,787 |

These tokens are what Ollama counted (input plus output). With 12 tasks, only the gap to "no memory" is clear. The arms with memory cannot be ranked. One no-memory failure also had a missing import, but its value was wrong too.

## What TRACE missed

Question IDs are in `scenarios.json`. TRACE default missed 22:

| Area | IDs | What happened |
| --- | --- | --- |
| Reworded decisions (11) | T06–T10, Q06, Q07, Q09, Q10, F06, F07 | Decisions in the brief are ordered by shared words, then newest first. With 14 decisions and about 6 or 7 shown, one with no shared words is left out. Showing just the newest six would already score 7/21 |
| Chat facts (4) | Q14, F13, F15, F16 | F13 found the right chat but not the message with the fix |
| Within a chat (2) | Q19, F19 | Short follow-ups such as "And in which format?". The Q19 answer had been shown earlier in that chat, so the agent would still have it |
| Reversed in chat (1) | Q24 | **Showed only the old answer** (sepia), not the later change |
| Unfinished work (4) | T26, Q26, Q27, F26 | T26 found the right chat but left out its last lines, which name the next step |

TRACE + MiniLM missed the same ones except F16 and F19.

When a decision was reversed only in chat, the old text was still shown in 5 of 6 cases (6 of 6 with MiniLM), with a time but no "replaced" label. BM25 and MiniLM search did the same in 6 of 6. Use `--supersedes` to avoid this.

Callers: `Invoice.grand_total` was missed (see below). Two calls in Click and one in TypeScript were listed as "possible", not confirmed.

Coding tasks failed by TRACE default: T07 and T11 (fact not retrieved), T05 and T08 (fact retrieved, model wrote wrong code). MiniLM also failed T09 (fact retrieved, model error).

## Product problems found in `3dbb1ef`

Items 2, 3 and 4 are fixed. Item 1 is fixed only for small talk.

1. **Memory is added to unrelated prompts.** In a project with a few decisions recorded without `--file`, send "hello" or "What's a good recipe for sourdough bread?" to the hook. It returns about 280 tokens of decisions. The README says TRACE adds items "that match".
2. **Decision choice ignores meaning.** MiniLM and the word vectors did not change which reworded decisions were found: all three TRACE set-ups scored 10/21 on the same questions.
3. **Decisions can appear twice.** For "thanks, that looks good" the same decisions came in the brief and again as recovered memory (T31, Q31).
4. **"No callers found" for a name TRACE does not know.** `trace callers Invoice.grand_total` in `mini_repo` says `no callers found`, with exit code 0, although one exists. `trace callers no_such_symbol_xyz` gives the same answer. The full name `parcel/invoice.py.Invoice.grand_total` does list possible matches.

## Method

- Scenarios were written before their author read TRACE's retrieval code, then frozen. sha256 of `scenarios.json`: `f5f263edd1b395f44f107446cdb40f2362f300188cb1836ed78991c26975d40f`. Nothing in it changed after the first scored run, and no gold label was corrected.
- Three invented projects, 41 chats, 124 turns, 42 current decisions and 6 replaced ones. Most turns are distractors.
- History was played through the installed Claude Code hooks (`UserPromptSubmit`, `Stop`) and `trace record`. Every question was asked in a new chat on its own copy of the project.
- BM25 and MiniLM search had the same history and a 3,000-character limit, matching TRACE's documented recall limit. MiniLM search used a similarity cut-off of 0.30, set before the first run.
- Reference tokens use tiktoken `o200k_base`. They compare text sizes and are not a bill.

### What the token numbers are

| Kind | Measured? |
| --- | --- |
| Reference tokens of the added text | Yes, memory and structure tables |
| Full input and output of a local model | Yes, coding pilot |
| Cached input | No |
| Billed tokens or cost | No. No paid model was used |

This benchmark does **not** show that TRACE lowers the cost of a real coding session.

### Set-up errors I made and fixed

- In the first run the MiniLM arm had no active model, because MiniLM only turns on in the runtime that `trace bootstrap --minilm` creates. It scored 52/81. I rebuilt it that way and now report the old set-up as "keyword-only".
- The first structure run ignored TRACE's "possible" matches, which it prints to the error stream. Both numbers are in the table.
- The "newest six" figure and the explicit search arm were added after I saw the first results.

### Not equal between arms

- The plain arms had replaced decisions removed by hand. That helps them.
- The two file arms assume someone keeps the file up to date. The whole-history file holds every answer, so 81/81 is by design. It grows with each chat; this history is short enough to fit.
- TRACE adds instructions and labels around its memory, which cost tokens. The search arms add bare text.
- TRACE can see earlier turns of the same chat. The search arms only got the last question.
- Graphify and TRACE were each allowed to name the file for one ambiguous function.

### Not run

- **Claude-Mem 17.19.0** (npm, `thedotmack/claude-mem`): NOT RUN. It needs Bun, a background worker and a model that turns tool activity into notes. That normally uses a Claude account or API key, which this test does not allow. These scenarios also contain chat only, not tool activity.
- **Graphify as chat memory**: NOT RUN. Its document extraction needs a model. Only its local code graph was tested. Package checked: `graphifyy` on PyPI, from `Graphify-Labs/graphify`.
- **Built-in agent memory**: NOT RUN. It needs a signed-in agent.

## Limits

- The author is an AI agent working for the TRACE project. This is not an outside review.
- The scenarios are invented, in English, and small. Real history is longer and messier. Some areas have only 6 questions.
- All history was stored within minutes, so the effect of age was not tested.
- One machine, one run per coding task, one small local model.
- The main results are for `3dbb1ef`. Only the memory questions were run again on the final build.

## Run it again

```sh
cd research/launch_benchmark
W=/tmp/trace-bench; WHEEL=/path/to/trace_recall-0.1.5-py3-none-any.whl; mkdir -p $W/home $W/minilm-home
RT=$W/minilm-home/.trace-memory/runtimes/semantic-bench/tools/trace-recall
for v in $W/static $W/keyword $RT $W/graphify; do uv venv -p 3.12 $v; done
uv pip install -p $W/static/bin/python "$WHEEL[static]"
uv pip install -p $W/keyword/bin/python "$WHEEL[semantic]" tiktoken
uv pip install -p $RT/bin/python "$WHEEL[semantic]"
uv pip install -p $W/graphify/bin/python graphifyy==0.9.132
HOME=$W/minilm-home $RT/bin/python -I -c "import trace_memory.enrollment as e; e.provision()"

export HOME=$W/home
$W/keyword/bin/python memory.py --static-python $W/static/bin/python --keyword-python $W/keyword/bin/python \
  --minilm-python $RT/bin/python --minilm-home $W/minilm-home \
  --minilm-model $W/minilm-home/.trace-memory/models/minilm-1110a24 --work $W/work --out $W/memory.json
$W/keyword/bin/python structural.py --static-python $W/static/bin/python --graphify $W/graphify/bin/graphify \
  --packages $W/static/lib/python3.12/site-packages --work $W/struct
$W/static/bin/python tasks.py --static-python $W/static/bin/python --minilm-python $RT/bin/python \
  --minilm-home $W/minilm-home --work $W/work     # needs Ollama with qwen3:8b, macOS
```

`memory.py` and `tasks.py` take about 3 to 4 minutes each. `structural.py` takes under a minute.
