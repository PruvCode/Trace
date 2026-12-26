# Security Policy

## Supported Versions

| Version | Supported          |
|---------|--------------------|
| 0.1.x   | :white_check_mark: |

TRACE is pre-1.0 research software. Security fixes are applied to the
latest `0.1.x` release only. There are no long-term-support branches.

## Reporting a Vulnerability

**Do not open a public issue for a suspected vulnerability.**

Use [GitHub private vulnerability reporting](https://github.com/PruvCode/Trace/security/advisories/new)
against this repository so details stay private until a fix is ready.

Include, where possible:

- what you ran (`trace` command, MCP call, or benchmark invocation)
- TRACE version (`trace --version`) and platform (OS, Python version)
- what you expected vs. what happened
- whether local memory data (`.agent-memory/memory.db`) was involved

Private reporting is enabled. Only you and the maintainers can see the report.

## What to Expect

- Acknowledgement within a reasonable time (best effort; this project
  has a single maintainer and no paid support).
- No fixed SLA is promised. Fixes are released as new patch versions
  with a short advisory note.
- Credit in the advisory notes if you want it (opt in).

## Scope Notes for Reviewers

- TRACE stores project memory in local SQLite
  (`<project>/.agent-memory/memory.db`). Keep the database and backup files
  in private directories and out of Git. SQLite storage and backup files
  are not encrypted. On macOS and Linux, TRACE limits the memory folder and
  database to the owning user. It does not change permissions on Windows.
  Local does not mean encrypted.
- An agent may include retrieved excerpts in model requests. The benchmark
  can also contact a configured provider. Review the provider and the
  project's capture settings before using sensitive data.
- TRACE reads Claude Code's session log for the current chat, to save messages
  sent while Claude is working and to notice when the chat was shortened.
- TRACE reads Antigravity's log for the current chat, to save finished replies, tell messages
  apart and notice when the chat was shortened.
- Secret redaction is best effort. For example, a bare AWS secret key or Azure
  key with no label is not caught.
- TRACE labels stored text as untrusted and shows hidden characters. A model can still act on instructions
  in a stored record, so prompt injection is not fully prevented.
- The optional MiniLM download is pinned to one revision and checked by SHA-256.
- Run integration setup only in trusted project checkouts. Use a separate
  OpenCode profile for tests. TRACE teardown retains project memory and
  disable markers for capture, the loaded plugin, and the integration MCP
  server. A separate MCP server you configured manually has its own lifecycle.
- Project-scoped storage checks reject redirected or shared database files.
  OS permissions still control who can read or write a project directory.
- The selected Git ref supplies approved rule definitions. TRACE cannot
  verify repository protection or the approver's identity. Pin a reviewed
  base commit in trusted CI. Executable checks run with their subprocess's
  permissions and are not a security sandbox. See the
  [rule approval model](docs/reference.md#project-rules-approved-engineering-notes).
- The general benchmark runner executes task code. Review task definitions
  before using it. The Phase 5 research comparison grades its synthetic
  edits separately in a restricted WASI environment.
