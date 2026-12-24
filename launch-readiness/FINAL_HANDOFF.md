# Final handoff

> Written for 0.1.6, which is now published. For the current state see [RELEASE_CHECKLIST.md](RELEASE_CHECKLIST.md).

Date: 2026-12-23. Branch: `launch-readiness`, from `c9cc9f1` (the 0.1.5 release commit). This file was written before the branch was merged. Nothing on it was published then.

## Verdict: CONDITIONALLY READY

The code on this branch is ready for a release. The launch is not, until these are done:

1. Done: 0.1.5 is on PyPI, with a GitHub release.
2. This branch passes CI and ships as **0.1.6**. People who install today get 0.1.5, which has the problems listed below.
3. The website is corrected ([WEBSITE_CHANGES.md](WEBSITE_CHANGES.md)). It says MIT on one page; the licence is Apache 2.0.

Lead with what the evidence supports: automatic memory across agents, on your machine, with project separation. Do **not** claim TRACE beats plain search, or that it lowers a bill. The tests do not show either.

## What changed

| Area | Before | After | Commit |
|---|---|---|---|
| New topic later in a chat | No memory after the first turn | Memory for each new topic, once | `845c426`, `f2c9c24` |
| Codex in linked worktrees | Nothing saved | Saved and recalled | `d23d36c` |
| Antigravity memory | Broken by `845c426`, never released | Sent with every request | `6c93924` |
| Reworded decisions found, default | 10 of 21 | 18 of 21 | `84e5080` |
| Reworded decisions found, MiniLM | 10 of 21 | 20 of 21 | `84e5080` |
| Greetings | About 280 tokens of memory | Nothing | `6f9e576` |
| Same message sent twice | Yes, sometimes | No | `9f556ab` |
| Database permissions (macOS, Linux) | Other accounts could read it after `trace init` | Owner only | `66cfc42` |
| Key formats missed when pasted alone | 19 | Those 19 are covered | `f26a938` |
| Warning on copied text in the brief | None | Added; hidden characters shown | `6c93924` |
| Turning automatic memory off | Left hooks behind | Removes them | `fa2b8d0` |
| `trace callers` with an unknown name | "no callers found" | An error | `47dc60f`, `a96e7eb` |
| Macs needed at once for release checks | 3 Apple silicon | 1 Apple silicon | `570fe69` |
| CI job that never got a machine | Failed until someone re-ran it | Re-run automatically | `6c414f5` |
| README, docs, demo, reports | Out of date | Rewritten from tested facts | `b93ee36`, `b60d9fb` and the last commits |

`git log --oneline c9cc9f1..launch-readiness` lists every commit. `9f556ab` includes a stricter filter that was tested, did worse, and was undone in `84e5080`.

## Tests that ran

| Test | Result |
|---|---|
| Full suite, basic install | 1,204 passed, 42 skipped |
| Full suite, with word vectors | 1,223 passed, 23 skipped |
| Live Codex 0.163.0 and Claude Code 2.1.295, 11 checks each | All passed on `570fe69` |
| Live OpenCode 2.2.5 and Codex with Claude Code together | Passed on `570fe69` |
| Live Codex 0.180.0, Claude Code 2.1.357, OpenCode 2.4.3 | Passed earlier on this branch. OpenCode fails check 11 |
| Memory questions | See [BENCHMARK_REPORT.md](BENCHMARK_REPORT.md) |
| Demo with a real hosted model | 6 of 6 |
| New one-Mac release check, run on this Mac | Python 3.11 passed. 3.12 stopped on the 5 minute download limit, on a slow connection. 3.13 did not run |

`6f9e576` came after the live checks. It only stops memory for greetings.

## Why CI was red

No test failed. GitHub cancels a job that waits 15 minutes for a machine. `main` failed for that reason and is green after a re-run. The 0.1.5 publish needed a `macos-15` machine for Python 3.11 and missed it seven times. It got one on attempt 8 and published. The check after publishing then installed 0.1.4, because PyPI's index was behind; it passed on attempt 9. That check now asks for the exact version and waits.

## Not verified

- Antigravity in this round.
- How well signed-in Codex and Claude Code use the memory. The live tests used a stand-in model.
- Windows ARM64, other Linux distributions, Python 3.14 beyond one install.
- This branch in GitHub's CI.
- Claude-Mem, and built-in agent memory, as comparisons.
- Billed tokens.

## Known weak spots

- Picking up unfinished work: 1 of 6 in both tests.
- Recorded decisions are added even to unrelated requests, once per chat.
- OpenCode chooses memory from the first message only.
- A decision reversed only in chat is not marked as replaced.

## Release

Follow [RELEASE_CHECKLIST.md](RELEASE_CHECKLIST.md). Every push, merge, tag and website change needs the owner's yes.
