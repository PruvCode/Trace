# Demo script

**Purpose:** show in 41 seconds that a decision made by a coding agent in one session is used by a new session that has no chat history.

- GIF: `docs/assets/demo.gif` (40.9 seconds, 928 x 670, 133 KB)
- Source recording: `launch-readiness/demo/recording.cast` (92.9 seconds)
- Scores for every counted run: `launch-readiness/demo/runs.jsonl`

## Result

The story worked in **6 of 6** counted runs: 5 repeats, then the recorded run. The first recording was used. No run was dropped after the script was final.

A run counts as a success when the agent records the decision itself, the second session has a different session ID, and both numbers in `retry.py` match the recorded decision.

| Run | Decision in session one | With TRACE | Without TRACE | First request tokens, with / without | Whole session tokens, with / without |
|---|---|---|---|---|---|
| 1 | 4 attempts, 15 s | 4, 15 | made up 3, 5 | 3,600 / 2,097 | 17,316 / 35,180 |
| 2 | 3 attempts, 45 s | 3, 45 | asked for the values | 3,562 / 2,076 | 11,175 / 29,708 |
| 3 | 4 attempts, 15 s | 4, 15 | asked for the values | 3,599 / 2,100 | 7,408 / 18,352 |
| 4 | 4 attempts, 15 s | 4, 15 | asked for the values | 3,558 / 2,100 | 7,480 / 28,644 |
| 5 | 4 attempts, 20 s | 4, 20 | made up 3, 2 | 3,556 / 2,103 | 11,365 / 155,720 |
| 6 (recorded) | 4 attempts, 20 s | 4, 20 | asked for the values | 2,345 / 2,103 | 10,637 / 10,590 |

Four earlier trials were used to build the script and are not counted. Their prompts, permissions or scoring were different. In all four, session two followed the decision.

## Reproduce

You need OpenCode 2.x (tested with 2.4.3), TRACE (tested with the 0.1.5 wheel and the `static` extra), Git and Python 3.12. The recorder also needs `asciinema==2.4.0`, `pyte` and `pillow` in the environment that `PYTHON` points to. The renderer uses the macOS Menlo font; pass `--font` to `render.py` elsewhere.

```sh
export OPENCODE_BIN="$(command -v opencode)" TRACE_BIN="$(dirname "$(command -v trace)")"
export PYTHON=/path/to/venv/bin/python

launch-readiness/demo/demo.sh                 # run it once in your terminal
launch-readiness/demo/repeat.sh 5 /tmp/runs   # repeat and score
launch-readiness/demo/record.sh /tmp/rec      # record, score and render
```

The scripts use a new temporary home folder. They do not read or change your OpenCode settings or your TRACE memory. No key or account was used. A new run gives different wording, and may give different numbers.

To render the saved recording again:

```sh
"$PYTHON" launch-readiness/demo/render.py launch-readiness/demo/recording.cast demo.gif \
  --footer "Real run, waits shortened.  agent = opencode run, opencode/deepseek-v4.1-flash-free"
```

## Storyboard

Times are for the finished GIF.

| Time | Screen | Caption on screen | What it proves |
|---|---|---|---|
| 0:00 | `trace install --agent opencode`, then two lines of `trace privacy` | 1. Turn on TRACE for this project | Capture is running and automatic recall is installed |
| 0:04 | The agent picks a retry policy and calls TRACE to record it | 2. Session one: the agent makes a decision | The agent, not the script, makes and records the decision |
| 0:17 | `trace preview` shows the saved decision | 3. That session is over. What will TRACE give a new one? | The decision is stored outside the chat |
| 0:22 | A new session writes `retry.py`, then `cat retry.py` | 4. Session two: a new process with no chat history | The new agent continues with the same numbers |
| 0:32 | The same request without TRACE | 5. Same prompt and model, new folder, no TRACE | Without the memory, the agent has to ask |

## Voice-over (optional)

> Coding agents forget when a session ends. Here, an agent chooses a retry policy and TRACE saves the decision on this machine. The session ends. A new one starts with no chat history. TRACE adds the decision to its first message, and the agent writes the right values. Without TRACE, the same request ends with a question.

## Context size

The token numbers are the ones OpenCode reports: new input plus cached input.

- TRACE makes the first request **larger**. In runs 1 to 5 it added about 1,450 to 1,500 tokens. In the recorded run it added 242.
- The likely reason for the gap is that TRACE's tools were not yet connected when the recorded first request was sent, so it carried the memory text without the tool descriptions. We did not capture the requests to confirm this. Use the 1,450 to 1,500 figure when you describe the usual cost.
- The whole session used fewer input tokens with TRACE in 5 of 6 runs, because the other agent kept searching. In the recorded run the two were about equal. This is one small task that depends on a past decision, so do not turn it into a general savings claim.

## What is shortened or hidden

- Any wait over 1.6 seconds is cut to 1.6 seconds. This removes 48.9 seconds of the recording. The footer says so.
- Setup before the first line is not shown: making the temporary home and project, and one "Say hi." run, because TRACE capture needs the database OpenCode creates on its first run. The same setup for the second folder is also cut.
- The output of `trace install` is long JSON, so it goes to `/dev/null`. The command on screen shows this.
- `agent` is a small shell function. It runs `opencode run --standalone --auto --format json -m MODEL` and passes the result to `view.py`, which prints text and numbers as received, counts reads and searches, and shortens file paths to the file name.
- Commands are typed by the script. The screen is cleared once, before part 3.
- The GIF renderer adds the footer and the final 3-second hold. No output was edited.

## What is real

- The host is OpenCode 2.4.3 and the model is `opencode/deepseek-v4.1-flash-free`, a free hosted model. It is not a fixture.
- Each part is a new OpenCode process with a new session ID. In all 6 runs, session two called no TRACE tool, so the decision came through automatic recall.
- Both agents have the same prompt, model and permissions: file tools only, no shell and no web. They use unrelated temporary folders, so the second cannot copy the first one's file.

## Limits

- TRACE stores memory locally, but this model is hosted, so the prompts and the recalled decision were sent to the model provider. All of it is made-up data.
- The local model `ollama/qwen3:8b` was tried first and not used. With default settings Ollama reported only about 2,050 input tokens and one reply took 34 seconds. With a 20,000-token context it failed with a compute error on a 16 GB Mac.
- Session one is told to record the decision. This demo does not show that an agent records decisions without being asked.
- Six runs of one small task show that the flow works. They are not a benchmark of answer quality.
- Free hosted models can change or disappear. Set `MODEL` to use another one.
