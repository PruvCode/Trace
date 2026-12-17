# TRACE Memory

TRACE keeps decisions, conversations and code references in a local project
database. Search for a symbol, check what calls it, or recover a past decision
from another coding session.

## Install in your project

Use Git, [uv](https://docs.astral.sh/uv/) and a persistent Python 3.11–3.13
with SQLite FTS5. Verify the SHA-256 of the reviewed wheel first. This is a
private preview of the `trace-recall` distribution. The PyPI project named `trace-memory` belongs to someone else.

For a [source install](docs/universal-agents.md#from-source), use a dedicated virtual environment.
For the wheel, from the project directory, replace the quoted path with the wheel's actual path.

```sh
uvx --no-config --no-build --from "/path/to/reviewed.whl" trace bootstrap
```

TRACE creates a persistent runtime and configures detected Codex, Claude Code,
Antigravity and OpenCode installations. Add `--preview` to inspect the plan,
`--interactive` for confirmation or `--agent codex` to select a host.
Review any permissions in the host and open a new session.

Use the **executable path printed by bootstrap** wherever this guide says
`trace`. Bootstrap leaves your shell PATH alone. To put `trace` on your usual
tool path instead, see [uv tool or pipx setup](docs/universal-agents.md).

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

Back up first with `trace backup /private/path/before.db`. Repeat bootstrap
with the new reviewed wheel in each project. For a separately installed
runtime, run its `trace update --all`. Verify with `trace doctor`.
Keep the old runtime for [host-specific rollback](docs/release-lifecycle.md#reviewed-wheel-lifecycle).

`trace uninstall --all` removes managed integrations in this project and
keeps your memory. Restart hosts to unload tools. Keep runtimes until every
project using them has been updated or detached.

## Privacy and help

Keep `.agent-memory/`, `.trace-service/`, local agent settings and backups
out of Git. The database is unencrypted. Hosts may send recalled text to
their provider. [Security](SECURITY.md) · [Troubleshooting](docs/install-troubleshooting.md)

[Host compatibility](docs/universal-agents.md) · [Backup and rollback](docs/release-lifecycle.md) ·
[Optional local search](docs/local-code-search.md) · [Architecture](docs/architecture/retrieval.md) ·
[Reference](docs/reference.md) · [Walkthrough](examples/auth-debug) ·
[Contributing](CONTRIBUTING.md) · [Apache 2.0 license](LICENSE) · [Notices](NOTICE) ·
[Prior MIT license](LICENSE-MIT)
