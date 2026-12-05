# Local code lookup and semantic search

`trace lookup --symbol refresh_token` returns an excerpt, source location, and resolved
calls for a known symbol. Repeat `--symbol` up to four times to look up several
definitions at once. Use `path::name` or a returned graph ID to resolve duplicate
names. Caller entries contain the calling symbol, path and call line. Callee entries
contain the target symbol, its definition path and line, and the call line.
Decision IDs link to active unassigned project decisions recorded against that
symbol. Open a decision with `trace graph --event ID`.

`trace lookup "describe the code here"` returns a short list of locations, with an
excerpt and relationships for the first result. These commands are available to
MCP clients through `lookup_code`, with either `symbols` or `query`.
Run `trace lookup-index .` for stemmed keyword search over code excerpts. It
needs no model or extra dependencies. Rerun it after source changes to include
new and changed excerpts. The default discovery scope is production code.
Use `--scope tests` or `--scope all` to include tests in discovery.

## Optional semantic search

Install the `semantic` extra from this checkout, then prepare the two files from
the [pinned MiniLM revision](https://huggingface.co/sentence-transformers/all-MiniLM-L6-v2/tree/1110a243fdf4706b3f48f1d95db1a4f5529b4d41).
Place `tokenizer.json` and `onnx/model_quint8_avx2.onnx` together in one local directory.
Keep the model files inside the configured directory, including when copying
from a download cache. TRACE loads a private copy after checking both file
hashes, and uses ONNX Runtime's CPU provider. The runtime has
no model downloader or hosted inference path.

```sh
python -m pip install '.[semantic]'
export TRACE_SEMANTIC_MODEL_DIR=/absolute/path/to/model-files
trace semantic-index .
trace lookup --semantic "where do we stop retrying?"
trace context --semantic "why did we stop rerunning failed requests?"
```

For higher-quality code ranking on the comparison set, optionally set
`TRACE_CODE_MODEL_DIR` to the directory containing `tokenizer.json` and
`onnx/model.onnx` from the
[pinned CodeRankEmbed ONNX revision](https://huggingface.co/jamie8johnson/CodeRankEmbed-onnx/tree/151669b173750250e611e1be00c812f112ea6020).
CodeRankEmbed uses more disk space and runs solely on CPU in TRACE.
Rerun `trace semantic-index .` after changing the configured model.
Finding recall continues to use MiniLM.

For MCP set `TRACE_SEMANTIC_MODEL_DIR` in the server process environment and call
`lookup_code` or `search_context` with `semantic: true`. A missing model or index
leaves lexical lookup available. Exact symbol, path, and explicit literal search
use the existing exact or lexical routes. Automatic prompt recall uses the
existing SQLite search path.

Both indexes live in the project SQLite database, and semantic indexing also
refreshes the code keyword index. The vector index
indexes up to 10,000 code definitions and 10,000 recent unassigned findings.
Project transcripts and task-bound findings are outside the semantic index.
Superseded, deleted, and newly task-bound findings are filtered at query time.
Code vectors and keyword postings for changed files are ignored until refreshed. Run
`trace semantic-index .` after edits and new findings. It reuses unchanged
vectors. Model files stay separate from project backups. A model-connected
agent can still forward excerpts and recalled records to its configured provider.

The local benchmark in
[`research/scubiee_comparison`](../research/scubiee_comparison) measures shared
code location against Scubiee and compares TRACE's lexical and semantic routes.
