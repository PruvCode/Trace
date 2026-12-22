# TRACE installation troubleshooting

Use the reported stage and the executable printed by bootstrap. Run
`trace doctor --project PATH` from a separate terminal. The report shows
local registrations. Host approval and actual message delivery require
a fresh host session.

| Symptom | Action |
| --- | --- |
| Environment check fails | Check Git, uv and a durable Python 3.11–3.13 with SQLite FTS5. Pass `--python 3.12` before `--from` to select an installed interpreter. |
| No compatible wheel | Check Python, OS and CPU. Use a supported interpreter with binary wheels for MCP and the Tree-sitter grammars. Avoid forcing a source build. |
| No network | Provide a reviewed local wheelhouse for the exact OS and Python. Set `UV_NO_INDEX=1` and `UV_FIND_LINKS` to its directory before running uvx. |
| Executable missing | Bootstrap prints an absolute path. Quote paths with spaces. Use the PowerShell call operator `&` on Windows. In ordinary tool installations check `uv tool dir --bin` or `pipx environment`. Restore a removed base Python or install a new reviewed runtime and refresh registrations. |
| Missing host | Put its executable on PATH, or explicitly pass `--agent`. Verify the app version and supported scope in the [host matrix](universal-agents.md). |
| No memory in a new chat | Review project trust, hook and MCP approval inside the host. Check `trace privacy --json`. To resume a deliberately paused host use `trace service start --agent HOST`. Restart it. |
| Conflict, drift or pending setup | Close the host. Back up local configuration. Resolve duplicate keys, custom entries, JSONC, symlinks, or a moved project before retry. Do not delete unrelated entries. Use the same release to resume a pending transaction. |
| Locked or unwritable memory | Close clients and check ownership of the project, SQLite files and parent directories. Keep private storage outside shared or redirected paths. Never run the installer as administrator. |
| Newer database schema | Stop. Use the newer compatible version or restore a copy of the backup into a separate empty project. |
| Recall misses reworded questions | Rerun bootstrap with `--minilm`. With `--json`, `recall` shows what was installed and `recall_skipped` why a better option was not. |
| Semantic assets missing | Default lexical lookup works offline. Install `python -m pip install 'trace-recall[semantic]'` in a dedicated virtual environment. Follow the [verified model guide](local-code-search.md), configure the model folder and run `trace semantic-index`. Only add `--transcripts` for opt-in conversation indexing. File presence alone does not prove model validity. |
| Hosted benchmark client missing | Install the `[provider]` extra. Corpus ingestion uses `[corpus]`. Neither is needed for ordinary memory. |
