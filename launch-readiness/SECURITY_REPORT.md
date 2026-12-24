# Security and privacy report

Date: 2026-12-23. Code: branch `launch-readiness`, up to `6f9e576`. Checks ran on one Apple silicon Mac.

## Result

No confirmed critical vulnerability is open in the shipped code. Seven issues were found and fixed. The fixes are in 0.1.6 and later. **None of them is in 0.1.4 or 0.1.5.**

## Fixed

| Problem | Effect | Fix | Test |
|---|---|---|---|
| `trace init` made the memory folder and database readable by other accounts on the machine | Another local account could read saved chats | `66cfc42`: folder 0700, database 0600; older databases are tightened when opened | `tests/memory/test_private_storage.py` |
| 19 provider key formats were saved when pasted with no label | Keys stored in plain text | `f26a938` | `tests/memory/test_secret_redaction.py` |
| "the password is X" in a sentence was saved | Password stored in plain text | `f26a938` | same file |
| The engineering brief had no untrusted-data warning | Hostile text a user once pasted could look like a project rule | `6c93924`: warning at the top of the brief | `tests/memory/test_live_delivery.py` |
| The brief passed hidden Unicode characters to the agent | Text could be hidden from a person reviewing it | `6c93924`: shown as escapes | same file |
| A folder name was passed to the capture monitor as a separate option value | Not exploitable (no shell), but a name starting with `-` could be misread | `3dbb1ef` | `test_service_liveness.py` |
| Turning automatic memory off left hook entries in the agents' settings | They did nothing, but would fail once the runtime was deleted | `fa2b8d0`: removed | `tests/release/test_autonomous.py` |

## Checked, no problem found

| Area | What was tried |
|---|---|
| Path traversal and symlinks | `..`, absolute paths, links out of the project, option-like names, a linked database file. All refused |
| Command execution | Every process starts from an argument list, never a shell. Critical scanner alert on `_spawn`: input cannot become a command |
| Database queries | Hostile full-text search strings. No SQL reached the database |
| Slow regular expressions | The alert at `search_routing.py:89`: under 25 ms on 200,000 characters. False positive |
| Forged memory frames | Stored text cannot close or fake the history block; its boundary is a hash of the records |
| Project separation | Two projects never saw each other's memory, in live Codex, Claude Code and OpenCode |
| Worktrees | Concurrent worktrees kept separate tasks in Codex and Claude Code |
| Consent | Pausing or uninstalling stopped both saving and recall, live |
| MiniLM download | Pinned revision, SHA-256 checked before use. Setup asks first |
| Dependencies | `pip-audit`: no known vulnerabilities in three installs. Dependabot alerts: 0. Secret scanning: 0 |
| Telemetry | No telemetry in TRACE's own code. Dependencies were not audited for it |
| Deletion | `trace reset --yes` deletes the project's memory. Backups are made with 0600 permissions |

## Scanner alerts

About 93 code-scanning alerts were open. Each group was read. None was dismissed on GitHub, because that is the owner's decision.

On 2026-12-24 `main` had 152 open alerts: 20 critical, 131 high and 1 medium. The 20 critical ones are all "command line injection". Four are in shipped code (`memory/opencode_service.py`, `memory/rule_checks.py`). They start Python with an argument list and no shell, so text cannot add a command. The rest are in tests, research and packaging scripts. This was a reading of those four, not an outside review.

From the first reading: Path alerts are about paths the local user types, or paths that are checked first. The rest are style or unused-code notes.

## Limits that stay

- **Local does not mean encrypted.** The database is plain SQLite. Anyone who can read your account's files can read it. Use disk encryption. TRACE sets owner-only permissions on macOS and Linux, not on Windows.
- **Recalled text can leave your machine.** TRACE hands it to your agent, and the agent sends it to its model provider.
- **Redaction is best effort.** A bare AWS secret key or Azure key with nothing next to it looks like random text and is not caught.
- **Prompt injection is reduced, not solved.** TRACE labels stored text as untrusted. A model can ignore a label.
- **No automatic expiry.** Memory stays until you reset or delete it.

## For the owner

- Dependabot security updates are off in the repository settings. Turning them on is free.
- Private vulnerability reporting is on.
