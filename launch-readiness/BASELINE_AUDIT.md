# Baseline audit

Taken live on 2026-12-23, before any launch change. Repository commit `c9cc9f1` (`main`, tagged `v0.1.5`).

## Release state

| Item | Observed |
| --- | --- |
| PyPI latest | **0.1.4** (2026-12-22). 0.1.2 and 0.1.3 are also listed. |
| Repository version | **0.1.5**, merged and tagged. Not on PyPI. |
| Why they differ | [Publish run](https://github.com/PruvCode/Trace/actions/runs/51238099829): three Apple silicon jobs never received a GitHub machine. Every job that ran passed. |
| CI on `main` | Two of the last three CI runs show red. In both, the only unsuccessful job is `test (macos-latest)`, cancelled with zero steps run. CodeQL passed. |
| Open pull requests | Five, all Dependabot: uv 0.14.0, tokenizers <2, ruff 0.17.8, openai 3.74.1, pyyaml 6.0.5 |
| Issues | None open, one closed |
| Repository | Public, Apache-2.0, 19 stars, 4 forks |

## Security signals

| Item | Observed |
| --- | --- |
| Code scanning | 93 or more open alerts: one critical (`py/command-line-injection`), one `py/polynomial-redos`, the rest `py/path-injection`. None had been dismissed or triaged. |
| Dependabot alerts | None open |
| Known dependency vulnerabilities | `pip-audit` found none in the plain, static or MiniLM environments |
| Secret scanning | On, with push protection. No open alerts |
| Private vulnerability reporting | On. `SECURITY.md` still says it may not be |

## Installation (published 0.1.4, this Mac, clean profiles)

Ten cases ran. Details are in [INSTALLATION_MATRIX.md](INSTALLATION_MATRIX.md). Found:

1. The documented next step `trace doctor` fails on macOS. `/usr/bin/trace` is Apple's tool, and bootstrap does not put TRACE on `PATH`.
2. Python 3.14 is outside the documented 3.11–3.13 range, but the install continued with exit code 0.
3. Uninstall restored settings. Existing Claude JSON files keep their content but are reformatted.

## Agent integrations (0.1.5 package, real programs, local fake model)

| Host | Baseline result |
| --- | --- |
| Codex 0.180.0 and Claude Code 2.1.357 | Passed, including recall in both directions |
| OpenCode 2.4.3 | Live test **failed** in both modes. Cause under investigation at baseline |
| Antigravity | App installed, no command-line program. Not run at baseline |

## Documentation and website

| Problem | Where |
| --- | --- |
| Benchmarks labelled "CURRENT MAIN VERIFIED" were measured on 0.1.2 at `56f7b0a` | Website `/benchmarks` |
| Test count 1,092. The current suite has 1,161 passing | Website home |
| `trace doctor` shown with no executable path | Website, README |
| "Hooks leave raw host transcript files alone". Since 0.1.5, TRACE reads Claude Code's session log for messages sent mid-task | `docs/universal-agents.md` |
| Different counts for the same suites: ARB 119 or 120, RepoQA Go 65 or 64 | Repository report and website (different commits) |
| Tested link points to an older run | README, `docs/universal-agents.md` |
| No website link in the package metadata | PyPI |
| Internal working ledgers (`docs/autopilot`, `docs/engineering-audit`) sit beside user docs | Repository |

The website's source is not in this repository and was not found on this Mac.

## Benchmarks

- Existing infrastructure: `benchmark/`, `tasks/`, `corpus/`, `research/`, `docs/benchmarks/`.
- Published results are self-conducted, and several are adaptations (retrieval only, no official grading).
- The local coding cohort is small (20 scenarios, one 8B model). TRACE passed 9 of 20, notes 3, native 1. The absolute pass rate is low.
- RepoQA Python fell from 80–81% historically to 69%. The repository report discloses this.

## Known limits at baseline

- Decisions are saved only when a person or agent records them. `trace decisions` suggests candidates from saved chats.
- Automatic context holds up to four items and 3,000 characters, so older items can be missed.
- Antigravity delivery uses a host field marked deprecated.
- The database is not encrypted. Redaction is best effort.
