# Retrieval Failure Attribution & Oracle Analysis

## Stage C Pre-Remediation Failure Causes
1. **Insufficient Semantic Fallback (Defect 1)**: On the 28Q development-exposed cohort (`20/28`), all 8 misses returned 0 gold candidates in top-10 lexical results while `7/8` passed full-context `qwen3:8b` oracle generation. Two causes co-occurred: (a) partial 1-word FTS matches satisfied the `tier < threshold` gate without checking query-term/version coverage, skipping `should_embed`; (b) conversation-only DBs without precomputed `semantic_vectors` caused `rank_transcripts` to return `lexical` immediately.
2. **Legacy Routing of Conceptual Engineering Queries (Defect 2)**: `56/100` ContextBench Stage A queries bypassed `retrieval_candidates.gather_ranked` (`0.1896` delivered recall vs `0.5441` on unified-routed queries).
3. **Single-Symbol Per-File Bottleneck (Defect 3)**: `RetrievalCandidate` kept only 1 representative node per file (`F9` 110 misses), discarding non-overlapping spans and `file_lookup_fts` span hits on unparsed config/doc files.
4. **Serialized Token-Budget Overflows (Defect 4)**: `95/100` overflows at 256 tokens and `56/100` at 512 tokens because `optimize_cards` ignored header/metadata overhead when `token_budget` was set.
5. **Temporal Safety (Defect 5)**: Unverified timestamps or decorative numbered prefixes could silently hide conflicting decisions unless chronological trustworthiness, scope equality, and authority were verified.
