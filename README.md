# TRACE Memory

TRACE keeps decisions, conversations and code references in a local project
database. Search for a symbol, check what calls it, or recover a past decision
from another coding session.

[![PyPI](https://img.shields.io/pypi/v/trace-recall.svg)](https://pypi.org/project/trace-recall/)

## Install in your project

Start in a trusted project with Git, [uv](https://docs.astral.sh/uv/) and a persistent Python 3.11–3.13 with SQLite FTS5. Tested on macOS (Apple Silicon and Intel), Linux (x86-64 and ARM64) and Windows x64.

```sh
uvx --from trace-recall trace bootstrap
```

Bootstrap creates a persistent runtime in your home directory, initializes local memory and configures detected Claude Code, Codex, OpenCode and Antigravity clients. No model download or API key is required. Use `--preview` to inspect changes, `--interactive` for confirmation or `--agent codex` to select one host. Review host permissions and open a fresh session. For other MCP clients use `trace mcp`.

Use the **printed executable path** in place of `trace` below. Bootstrap leaves PATH unchanged. Keep the base Python installed.

### Install just the CLI

Pick one method for [trace-recall](https://pypi.org/project/trace-recall/). Use pip inside an isolated Python environment. Avoid environments containing the older distribution named `trace`.

```sh
pip install trace-recall
pipx install trace-recall
uv tool install trace-recall
```

Then run `trace install --all` inside each trusted project, or `trace init` for local CLI use alone. If your shell cannot find `trace`, check the installer's bin directory or use the absolute path.

## Verify and retrieve a decision

```sh
trace doctor
trace record --type decision --message "Use three retry attempts."
trace context "retry attempts"
```

The last command should return your decision. Try `trace lookup SYMBOL` for
callers or `trace graph --impact PATH` for dependencies. Other MCP clients
can use the configuration printed by `trace mcp`.

## How much context gets sent?

TRACE checks evidence against current files and can link stack traces to code
and tests. The default delivery mode is `legacy`. Opt into
`TRACE_CONTEXT_DELIVERY_MODE=adaptive` to budget context, keep mandatory
constraints and avoid repeating verified, unchanged information. Savings vary
by task, model and caching. See the [benchmarks](docs/benchmarks/README.md).

OpenCode uses `TRACE_OPENCODE_TOOL_CATALOG=core` by default. Set it to
`minimal` for one expansion tool or `none` for plugin-only operation before setup.

## Update or remove

Back up first with `trace backup /private/path/before.db`. Run `uvx --refresh --from trace-recall trace bootstrap` in each enrolled project. For a separate CLI use `pip install --upgrade trace-recall`, `pipx upgrade trace-recall` or `uv tool upgrade trace-recall`, then `trace update --all`. Verify with `trace doctor`.
Keep the old runtime for [host-specific rollback](docs/release-lifecycle.md#reviewed-wheel-lifecycle).

`trace uninstall --all` removes managed integrations in this project and
keeps your memory. Restart hosts to unload tools. Keep runtimes until every
project using them has been updated or detached.

After detaching all projects, remove a separately installed CLI with `pip uninstall trace-recall`, `pipx uninstall trace-recall` or `uv tool uninstall trace-recall`. For a bootstrap runtime, remove only its unused version directory under `~/.trace-memory/runtimes`.

## Develop from source

See [the source setup](docs/universal-agents.md#from-source) for checkout and development instructions.

## Privacy and help

Keep `.agent-memory/`, `.trace-service/`, local agent settings and backups
out of Git. The database is unencrypted. Hosts may send recalled text to
their provider. [Security](SECURITY.md) · [Troubleshooting](docs/install-troubleshooting.md)

[Host compatibility](docs/universal-agents.md) · [Backup and rollback](docs/release-lifecycle.md) ·
[Optional local search](docs/local-code-search.md) · [Architecture](docs/architecture/retrieval.md) ·
[Reference](docs/reference.md) · [Walkthrough](examples/auth-debug) ·
[Contributing](CONTRIBUTING.md) · [Apache 2.0 license](LICENSE) · [Notices](NOTICE) ·
[Prior MIT license](LICENSE-MIT)
