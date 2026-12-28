# Release checklist

**PASS** means checked with evidence. **INCOMPLETE** means not checked yet, or waiting. Version to release: **0.1.8**. Updated 2026-12-28.

## Gates

| Gate | State | Evidence |
|---|---|---|
| Clean install, upgrade and rollback on tested systems | See the candidate run linked in the release pull request | "Validate TRACE candidate" installs, upgrades, rolls back and removes the built package on Linux, Windows and macOS |
| No new test failures | See the release pull request | CI on Linux, Windows and macOS |
| 0.1.7 databases still work | PASS | Real 0.1.7 from PyPI, then the 0.1.8 package: every row kept and recalled, and 0.1.7 can still open the file |
| Decisions about changed code carry a warning | PASS for all four agents | `research/phase6/freshness_checks.py` and [universal-agents.md](../docs/universal-agents.md) |
| Integration claims match behaviour | PASS for Codex, Claude Code and OpenCode | [INTEGRATION_VERIFICATION.md](INTEGRATION_VERIFICATION.md) |
| Memory passes between all three agents | PASS, all six directions | `research/phase6/cross_agent_checks.py` |
| `auto` works in new projects after consent | PASS for Codex and Claude Code on macOS | `research/phase6/workspace_checks.py --auto` |
| Antigravity checked live | PASS for CLI 1.6.4 on macOS | `research/phase6/antigravity_checks.py`, with a local stand-in model. The desktop app and IDE were not checked |
| No confirmed critical vulnerability open | PASS, by our own review | [SECURITY_REPORT.md](SECURITY_REPORT.md) |
| Benchmark claims can be repeated | PASS | [BENCHMARK_REPORT.md](BENCHMARK_REPORT.md). Not run again for 0.1.8 |
| No general token-saving claim | PASS | README, PyPI text, docs and website |
| Outside testers | INCOMPLETE | [BETA_TEST_PROTOCOL.md](BETA_TEST_PROTOCOL.md) is ready. Nobody has been invited |

## Release 0.1.8

Each step marked **owner** needs the owner's yes.

1. **Owner:** merge the release pull request when it is green.
2. **Owner:** tag that commit on `main` as `v0.1.8`. This starts "Publish TRACE": tests, TestPyPI, a test install, PyPI, a production install, then the GitHub release.
3. **Owner:** deploy the website ([WEBSITE_CHANGES.md](WEBSITE_CHANGES.md)) and change the repository description, which still promises lower token use.
4. Check that PyPI shows 0.1.8 and install it on a clean account.
5. **Owner:** run the five-person beta.
6. **Owner:** write and submit the Show HN post in your own words. See [HN_FOUNDER_BRIEF.md](HN_FOUNDER_BRIEF.md).

## If it goes wrong

- PyPI versions cannot be replaced. Yank the bad version and release the next number.
- Users can go back with `uvx --from trace-recall==0.1.7 trace bootstrap`. Take a `trace backup` first.
