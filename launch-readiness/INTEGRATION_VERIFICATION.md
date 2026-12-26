# Integration verification

Date: 2026-12-23, Apple silicon Mac. Every check used the real program in a clean, separate profile.

**What this proves:** what TRACE saved, and what reached the request sent to the model. The model was a local stand-in that records requests. It does not show how well a real, signed-in model uses the memory.

## Result

| Check | Codex 0.180.0 | Claude Code 2.1.357 | OpenCode 2.4.3 | Antigravity |
|---|---|---|---|---|
| 1. Saves questions and answers | VERIFIED | VERIFIED | VERIFIED | INCOMPLETE; answers UNSUPPORTED |
| 2. Decisions reach a new session | VERIFIED | VERIFIED | VERIFIED | INCOMPLETE |
| 3. Rejected options and reasons can be found | VERIFIED | VERIFIED | VERIFIED | INCOMPLETE |
| 4. Newest decision wins | VERIFIED | VERIFIED | VERIFIED | INCOMPLETE |
| 5. Memory arrives without being asked for | VERIFIED | VERIFIED | PARTIAL | INCOMPLETE |
| 6. Unchanged memory is not sent twice | VERIFIED | VERIFIED | VERIFIED | Sent on every request, by design |
| 7. Projects stay separate | VERIFIED | VERIFIED | VERIFIED | INCOMPLETE |
| 8. Concurrent worktrees stay separate | VERIFIED | VERIFIED | VERIFIED | INCOMPLETE |
| 9. Restart keeps memory | VERIFIED | VERIFIED | VERIFIED | INCOMPLETE |
| 10. Turning it off stops saving and recall | VERIFIED | VERIFIED | VERIFIED | INCOMPLETE |
| 11. New topic later in the same chat | VERIFIED | VERIFIED | FAILED | INCOMPLETE |

Other MCP clients get tools only. Nothing is saved or recalled automatically there.

## Added for 0.1.7, 2026-12-24

Codex 0.180.0-alpha.5, Claude Code 2.1.355 and OpenCode 2.4.3, with the same method.

| Check | Codex | Claude Code | OpenCode | Antigravity |
|---|---|---|---|---|
| Memory saved by each agent reaches the other two | VERIFIED | VERIFIED | VERIFIED | INCOMPLETE |
| A chat stays in its project after the agent changes folder | VERIFIED | VERIFIED | VERIFIED | INCOMPLETE |
| The agent is told TRACE is running | VERIFIED | VERIFIED | VERIFIED | INCOMPLETE |
| A question naming TRACE gets its status | VERIFIED | VERIFIED | First message only | INCOMPLETE |
| `auto`: new projects, isolation, project setup first, revoking | VERIFIED | VERIFIED | UNSUPPORTED | UNSUPPORTED |

Repeat with `python -m research.phase6.workspace_checks` and `python -m research.phase6.cross_agent_checks`.

## Why some are not green

- **OpenCode.** TRACE picks memory from the first message of a chat. A later topic, or a resumed chat, gets no new automatic memory. The agent can still search with TRACE's tools.
- **Antigravity.** The table is about 0.1.7. The code after it saves replies, sends memory once and uses the supported field. CLI 1.6.4 passed `python -m research.phase6.antigravity_checks` on 2026-12-26. The rest of this entry is about 0.1.7. It and was not run in this round. An older signed-in check on Windows (App 2.34.0) saved prompts and delivered memory. It did not save answers. Delivery used a field its maker marks as deprecated. Automated tests cover TRACE's side only.

## Fixed during this work

| Problem | Hosts | Commit |
|---|---|---|
| Recall stopped after the first finished turn of a chat | Codex, Claude Code | `845c426` |
| Nothing was saved in a linked worktree | Codex | `d23d36c` |
| Memory was lost after the first request of a chat (introduced by `845c426`, never released) | Antigravity | `6c93924` |

Codex runs the main checkout's hooks inside linked worktrees. Set TRACE up in the main checkout **and** in the worktree.

CI pins older versions: Codex 0.163.0, Claude Code 2.1.295 and OpenCode 2.2.5. On `6c93924` the first two passed all 11 checks here, and OpenCode passed CI's own check.

## Repeat it

```
python -m research.phase6.live_checks codex --binary PATH --python PYTHON_WITH_TRACE --scratch NEW_FOLDER
```

Use `claude` or `opencode` in place of `codex`. CI also runs `universal_smoke` (Codex and Claude Code reading each other's memory) and `native_smoke` (OpenCode) on Linux, Windows and macOS.
