# Installation matrix

Date: 2026-12-23. Command: `uvx --from trace-recall trace bootstrap`, plus the options named below.

- **VERIFIED**: ran and passed. **INCOMPLETE**: not run. **FAILED**: ran and did not work.
- "Local" means this Apple silicon Mac with a clean, separate home folder, using published 0.1.4 (10 cases) and the package built from this branch (12 cases).
- "CI" means [run 51238099829](https://github.com/PruvCode/Trace/actions/runs/51238099829) on the 0.1.5 release commit.

## Platforms

| Platform | Python | Evidence | Result |
|---|---|---|---|
| Linux x64 (Ubuntu) | 3.11, 3.12, 3.13 | CI | VERIFIED |
| Linux ARM64 (Ubuntu 24.04) | 3.11, 3.12, 3.13 | CI | VERIFIED |
| Windows x64 | 3.11, 3.12, 3.13 | CI | VERIFIED |
| macOS Intel (15) | 3.11, 3.12, 3.13 | CI | VERIFIED |
| macOS Apple silicon (15) | 3.12, 3.13 | CI | VERIFIED |
| macOS Apple silicon (15) | 3.11 | Same check, same package, run locally | VERIFIED locally; CI job waits for a GitHub machine |
| macOS Apple silicon | 3.14 | One local install | Installed; not in the test matrix, so not claimed |
| Windows ARM64, other Linux distributions | any | none | INCOMPLETE |

CI installs, upgrades from an older package and uninstalls. It does not sign in to real agents.

## Cases (local)

| Case | Result |
|---|---|
| Clean machine, no agents configured | VERIFIED |
| All supported agents, then uninstall | VERIFIED: nothing left behind, nothing else changed |
| Agent settings already exist | VERIFIED: kept. Claude Code's JSON keeps its content but is reformatted; Codex's TOML is identical |
| Two projects | VERIFIED: separate memory |
| Project found and set up automatically | VERIFIED |
| Website command `bootstrap --all` | VERIFIED |
| MiniLM approved | VERIFIED: a reworded question was answered |
| MiniLM host unreachable | VERIFIED: falls back to the bundled word vectors and says why |
| Offline after install | VERIFIED |
| Offline first install | Fails clearly (exit 2). The first install needs PyPI |
| Memory readable only by its owner | VERIFIED on this branch. **FAILED** on 0.1.4 |
| Typing `trace doctor` on macOS | **FAILED**: runs Apple's own `/usr/bin/trace`. Use `uvx --from trace-recall trace doctor` |

## Known gaps

- Steps to remove everything: question 24 in [TECHNICAL_FAQ.md](TECHNICAL_FAQ.md).
- Memory is kept after uninstall on purpose. `trace reset --yes` deletes it.
