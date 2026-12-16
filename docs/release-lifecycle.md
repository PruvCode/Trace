# TRACE install, upgrade, and rollback

TRACE 0.1.x is an experimental research preview. Use a reviewed source
checkout or a wheel built from that checkout. Keep the virtual environment
in place while any host uses it. Integration commands store the
environment's Python path. See the [preview changelog](../CHANGELOG.md).

For the cross-platform installer and multi-agent lifecycle, follow
[TRACE for coding agents](universal-agents.md). The steps below cover
legacy OpenCode setup. Review the
[rule approval model](reference.md#project-rules-approved-engineering-notes)
before making executable checks a CI requirement.

## Reviewed wheel lifecycle

Use the [one-command installer](universal-agents.md#install-the-package) in
each trusted project. Keep the printed path to each version. To upgrade, close
your hosts, save a private snapshot with `trace backup /private/path/before.db`
and run bootstrap with the replacement wheel. Select previously registered
hosts if you use explicit selection. Check the new executable with `doctor`.

For Codex, Claude and Antigravity, run the new executable with
`rollback --agent HOST` to restore the previous registration. Keep the old
runtime and verify with its doctor. For OpenCode, detach using the current
executable and run the old executable with `install --agent opencode`.
For a new host, rollback removes its entries. A registration rollback does
not rewrite your database. Use a separate, verified pre-upgrade backup if a
previous release cannot open the new schema. Never lower SQLite user_version.

To detach, close active sessions, run `trace uninstall --all` and reopen hosts.
For permanent deletion after checking the project and making any wanted backup,
run `trace reset . --yes`. Copies, exported data, host transcripts and external
backups have separate lifecycles. Remove a private runtime folder printed by
bootstrap only after checking every project for remaining references. Use
`uv tool uninstall trace-recall` or `pipx uninstall trace-recall` only for a matching tool
you installed through that manager.

## Install and verify

If you have a reviewed Windows x64 bundle, use the [one-command installer](../packaging/windows/START-HERE.txt).
It installs into a versioned directory under `%LOCALAPPDATA%\TRACE`. After an
upgrade, rerun project setup from the new version to refresh the Python path
in OpenCode. Earlier installations remain available while projects reference them.

1. In the reviewed source checkout, update the virtual environment’s installer with `python -m pip install --upgrade pip`, then run `python -m pip install -c constraints.txt .`. For a wheel, substitute its filename for `.`.
2. Run `trace --version`. Change to the project you want to enable and run `trace init`.
3. Open OpenCode once to create its local database, then exit it. Run `trace setup opencode --transparent` in the project and check `trace service status`. Restart OpenCode to load the project plugin.
4. Setup updates TRACE's MCP and plugin entries in a plain UTF-8 `opencode.json`. For JSONC, take the executable and arguments from `trace mcp` and place them in a single OpenCode `command` array. Use `mcp.trace-memory` on OpenCode 1.x and `mcp.servers.trace-memory` on 2.x, with `type` set to `local`. The automatic installer leaves JSONC alone.
5. Run `trace privacy` to check capture and recall settings. Run `trace preview` to inspect the memory TRACE can assemble for a new request.

Transparent capture starts with new activity after setup and is project-scoped. TRACE opens OpenCode's database read-only. Recalled content can be sent to the configured model provider. The optional structured pytest capture stays off until you enable it for the project.

## Back up and upgrade

```text
trace backup /path/to/private/trace-before-upgrade.db
trace teardown opencode
trace init
trace setup opencode --transparent
trace status
```

Use a new destination in an existing private directory. The backup command takes a consistent SQLite snapshot, including committed data still in the write-ahead log. TRACE completes the snapshot in a temporary file and publishes it under the requested name. It refuses to overwrite an existing file. Keep a separate private copy of `opencode.json` if you need to restore its exact formatting or settings.

The default backup timeout is 30 seconds plus one second per 10 MiB of
SQLite pages, capped at 600 seconds. The rate is an allowance estimate.
Use `trace backup /path/to/new-snapshot.db --timeout 120` to set the overall
allowance in seconds. A separate 30-second stall limit applies if the copy
stops making forward progress. SQLite reports progress between copy steps,
so a blocked step can run past either timeout before TRACE detects it.

Install the new package before the first command if your old version has no `trace backup` command. Take the backup before running `trace init` or setup against the existing project. Run teardown and close OpenCode before upgrading the local store. After setup, restart OpenCode and inspect task, event, transcript, and capture status.

## Disable or roll back

Run `trace teardown opencode` before uninstalling the Python package. Teardown stops capture and removes recognized TRACE integration entries and plugins. The memory database, unrelated configuration, and disable markers remain. Current TRACE plugins and integration-managed MCP servers check the integration marker even while still loaded. Restart OpenCode to unload the plugin and refresh its tool list. If teardown reports a config it could not edit, remove only TRACE's entries by hand.

Reset waits for the capture locks and leaves memory in place if capture cannot stop. It disables OpenCode injection and its managed MCP server until setup. It pauses enrolled native hosts until an explicit `trace service start --agent HOST`, even after `trace init`. To test a rollback, create an empty project and initialize it with the version you plan to restore. Place a copy of the pre-upgrade snapshot at `.agent-memory/memory.db` in that disposable project while TRACE and OpenCode are closed. Open the copy with the earlier version and verify its memory. Keep the upgraded database and the backup separate. Copying a live SQLite database file by itself can omit committed WAL data.

For CLI and MCP use, follow the supported versions in the [compatibility matrix](universal-agents.md#compatibility-matrix). For benchmark evidence, see the [Phase 5 comparison protocol](../research/phase5/COMPARISON.md).

## Reproduce the native compatibility check

Install the wheel into a disposable environment. Supply the exact OpenCode executable you want to test and a new scratch directory.

```text
python -m research.phase6.native_smoke --major 2 --binary OPENCODE_EXE --python VENV_PYTHON --scratch NEW_SCRATCH_DIR
```

Use `--major 1` for the 1.x configuration shape. The check creates a separate OpenCode profile and sends synthetic prompts to a loopback fixture. It reports capture, injection, MCP connection, model-facing tool visibility, and teardown independently. OpenCode 2.x defaults to standalone in this check. Add `--managed` to start and stop a managed server in the disposable profile on its own loopback port. The probe invokes TRACE’s evidence tool when the native provider request exposes it.
