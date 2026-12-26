# Choose a coding agent

TRACE works across agents in the same project. Run
[bootstrap](../README.md#installation) to detect installed clients, or append
one of these options.

| Client | Option | How context arrives |
| --- | --- | --- |
| Codex | `--agent codex` | Prompt and stop hooks |
| Claude Code | `--agent claude` | Prompt and stop hooks |
| Antigravity | `--agent antigravity` | Before a request, in a single workspace. Replies are saved when the agent stops |
| OpenCode | `--agent opencode` | Local plugin and capture service |

For other clients, run `trace mcp` and register the printed command.
These clients can request memory through tools.

[Permissions and tested versions](universal-agents.md#host-support)
