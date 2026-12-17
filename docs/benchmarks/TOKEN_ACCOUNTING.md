# Token & Context Accounting

We separate **MiniLM reference tokenizer counts** (`tokenizer.json`, unpadded, untruncated) on delivered context/memory payloads from **provider generation telemetry** (`ollama_prompt_eval_tokens`, `ollama_eval_tokens`).

- ContextBench `reference_tokens` measures the serialized TRACE output delivered to a coding agent at each configured budget (`256, 512, 1024, 2048, 4096`), verified with **0 budget overflows** post-remediation.
- MemoryAgentBench `memory_tokens` measures the packed historical memory excerpt (`<= 1,024` ref tokens per query), reported separately from Ollama's actual `prompt_eval_count` (which includes system + user prompt wrapper tokens) and `eval_count`.
