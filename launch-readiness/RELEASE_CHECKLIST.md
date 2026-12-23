# Release checklist

**PASS** means checked with evidence. **INCOMPLETE** means not checked yet, or waiting. Version to release: **0.1.6**.

## Gates

| Gate | State | Evidence |
|---|---|---|
| Published install works on tested systems | INCOMPLETE | 0.1.4 on PyPI works. 0.1.5 waits for a GitHub Mac. 0.1.6 does not exist yet. [INSTALLATION_MATRIX.md](INSTALLATION_MATRIX.md) |
| No new test failures | PASS locally | 1,203 passed (basic install) and 1,222 passed (with word vectors) at `6f9e576`. CI has not seen this branch |
| No confirmed critical vulnerability open | PASS | [SECURITY_REPORT.md](SECURITY_REPORT.md) |
| Integration claims match behaviour | PASS for Codex, Claude Code and OpenCode | [INTEGRATION_VERIFICATION.md](INTEGRATION_VERIFICATION.md) |
| Antigravity checked live | INCOMPLETE | Not run in this round |
| Benchmark claims can be repeated | PASS | [BENCHMARK_REPORT.md](BENCHMARK_REPORT.md) |
| Demo uses real output | PASS: 6 of 6 runs, made with the 0.1.5 build | [DEMO_SCRIPT.md](DEMO_SCRIPT.md) |
| Docs match the release | PASS for the branch; must ship with 0.1.6 | README, `docs/`, `SECURITY.md` |
| Website matches the release | INCOMPLETE | [WEBSITE_CHANGES.md](WEBSITE_CHANGES.md) lists the edits. Not applied |
| Limits are disclosed | PASS | README, [TECHNICAL_FAQ.md](TECHNICAL_FAQ.md) |
| Privacy controls work as documented | PASS | Pause, revoke, reset and separation checked live |
| Users can report bugs and uninstall safely | PASS | Issue templates and private reporting are on. Uninstall restores settings |

## Release 0.1.6

Each step marked **owner** needs the owner's yes.

1. Wait until 0.1.5 is on PyPI. Its publish run is already going.
2. **Owner:** push `launch-readiness` and open a pull request. Wait for CI on Linux, Windows and macOS.
3. Done: `CHANGELOG.md` and `trace_memory/__init__.py` say 0.1.6.
4. **Owner:** merge when green.
5. **Owner:** tag that exact commit on `main` as `v0.1.6` and push the tag. This starts "Publish TRACE": tests, TestPyPI, a test install, PyPI, a production install, then the GitHub release.
6. If a Mac job is cancelled with no machine, the new retry workflow runs it again, up to 6 attempts. It works only once it is on `main`. The release now needs one Apple silicon machine for the install checks instead of three.
7. Check PyPI shows 0.1.6, then run `uvx --refresh --from trace-recall trace bootstrap` on a clean account.
8. **Owner:** apply [WEBSITE_CHANGES.md](WEBSITE_CHANGES.md) and deploy the website.
9. **Owner:** write and submit the Show HN post in your own words. See [HN_FOUNDER_BRIEF.md](HN_FOUNDER_BRIEF.md).

## If it goes wrong

- PyPI versions cannot be replaced. Yank the bad version on PyPI and release the next number.
- Users can go back with `uvx --from trace-recall==0.1.5 trace bootstrap`. Take a `trace backup` first.
