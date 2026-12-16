"""Exclusive regression tests for Priority 2: Native code-to-test evidence recovery.

Covers:
1. SQL LIMIT 80 truncation bug in test-reference edge discovery (>85 non-test importers).
2. Java Maven/Gradle src/main/java -> src/test/java *Tests.java sibling discovery.
3. Rust crate integration-test conventions (src/sync/mpsc/chan.rs -> tests/sync_mpsc.rs).
4. JS/TS monorepo __tests__ & playground/<feature>/__tests__/<feature>.spec.ts discovery.
5. Python mirrored leaf test directory (src/pkg/models/mt5/configuration_mt5.py -> tests/models/mt5/test_modeling_mt5.py)
   with strict <=4-file cap so broad directories are not flooded.
"""

from __future__ import annotations

from contextlib import closing
from pathlib import Path

from memory import query_intelligence, retrieval_candidates, store
from trace_memory import project


def _init_files(tmp_path: Path, files: dict[str, str]) -> Path:
    for rel, content in files.items():
        p = tmp_path / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content)
    project.init_project(tmp_path)
    project.index_lookup(tmp_path)
    return tmp_path


def test_sql_limit_does_not_truncate_test_importers(tmp_path):
    files = {
        "src/core.py": "def core_api():\n    return 42\n",
        "tests/zzz_core_test.py": "from src.core import core_api\ndef test_core():\n    assert core_api() == 42\n",
    }
    # Create 90 non-test files alphabetically before tests/ that import core_api
    for i in range(90):
        files[f"app/a_{i:03d}.py"] = "from src.core import core_api\ndef use():\n    return core_api()\n"
    _init_files(tmp_path, files)
    with closing(store.connect(project.db_path(tmp_path))) as conn:
        eng = query_intelligence.analyze("Update src/core.py and check tests")
        cands = retrieval_candidates.gather(conn, tmp_path, eng, scope="all")
        by_path = {c.path: c for c in cands}
        assert "tests/zzz_core_test.py" in by_path
        assert by_path["tests/zzz_core_test.py"].graph_relation == "TESTS"
        assert by_path["tests/zzz_core_test.py"].from_anchor_seed is True


def test_java_rust_ts_python_test_mirror_conventions(tmp_path):
    files = {
        # Java Maven mirror
        "mod/src/main/java/com/acme/HttpConfig.java": "public class HttpConfig { void init() {} }\n",
        "mod/src/test/java/com/acme/HttpConfigTests.java": "public class HttpConfigTests { void testInit() {} }\n",
        # Rust crate mirror
        "crate_a/src/sync/mpsc/chan.rs": "pub fn send_msg() {}\n",
        "crate_a/tests/sync_mpsc.rs": "fn test_send() {}\n",
        # TS monorepo & playground mirror
        "packages/vapor/src/component.ts": "export function mountComponent() {}\n",
        "packages/vapor/__tests__/component.spec.ts": "test('mount', () => {});\n",
        "playground/assets/sub/update.js": "export const asset = 1;\n",
        "playground/assets/__tests__/assets.spec.ts": "test('assets', () => {});\n",
        # Python mirrored leaf test dir
        "src/mylib/models/mt5/configuration_mt5.py": "class Mt5Config:\n    pass\n",
        "tests/models/mt5/test_modeling_mt5.py": "def test_mt5():\n    assert True\n",
    }
    _init_files(tmp_path, files)
    with closing(store.connect(project.db_path(tmp_path))) as conn:
        for src, expected in [
            ("mod/src/main/java/com/acme/HttpConfig.java", "mod/src/test/java/com/acme/HttpConfigTests.java"),
            ("crate_a/src/sync/mpsc/chan.rs", "crate_a/tests/sync_mpsc.rs"),
            ("packages/vapor/src/component.ts", "packages/vapor/__tests__/component.spec.ts"),
            ("playground/assets/sub/update.js", "playground/assets/__tests__/assets.spec.ts"),
            ("src/mylib/models/mt5/configuration_mt5.py", "tests/models/mt5/test_modeling_mt5.py"),
        ]:
            eng = query_intelligence.analyze(f"Find tests for {src}")
            cands = retrieval_candidates.gather(conn, tmp_path, eng, scope="all")
            by_path = {c.path: c for c in cands}
            assert expected in by_path, f"Expected {expected} for anchor {src}"
            assert by_path[expected].graph_relation == "TESTS", f"{expected} missing TESTS relation for {src}"
            assert by_path[expected].from_anchor_seed is True, f"{expected} missing from_anchor_seed for {src}"


def test_failure_localization_and_non_anchor_seeds_skip_mirror_expansion(tmp_path):
    """Verify edit2ripple (non-anchor exact seed) and trace2code (failure_localization)
    do not spawn mirrored test siblings that displace real implementation/ripple targets."""
    files = {
        "crate_a/src/task/builder.rs": "pub fn build_task() { join_set_run(); }\n",
        "crate_a/src/task/join_set.rs": "pub fn join_set_run() {}\n",
        "crate_a/tests/task_join_set.rs": "fn test_join_set() {}\n",
        "pkg/binding/form_mapping.go": "package binding\nfunc mapForm() {}\n",
        "pkg/binding/binding_test.go": "package binding\nfunc TestBinding() {}\n",
        "pkg/binding/extra_test.go": "package binding\nfunc TestExtra() {}\n",
    }
    _init_files(tmp_path, files)
    with closing(store.connect(project.db_path(tmp_path))) as conn:
        # Non-anchor exact seed `join_set_run` should NOT trigger mirrored tests/task_join_set.rs
        eng_edit = query_intelligence.analyze(
            "Anchor file: crate_a/src/task/builder.rs\nChange join_set_run signature"
        )
        cands_edit = {c.path: c for c in retrieval_candidates.gather(conn, tmp_path, eng_edit, scope="all")}
        if "crate_a/tests/task_join_set.rs" in cands_edit:
            assert cands_edit["crate_a/tests/task_join_set.rs"].graph_relation != "TESTS"

        # Failure localization mentioning binding_test.go should NOT flood with sibling *_test.go
        eng_fail = query_intelligence.analyze(
            "--- FAIL: TestBinding\npkg/binding/binding_test.go:2: assertion failed in mapForm"
        )
        assert eng_fail.intent == "failure_localization"
        cands_fail = {c.path: c for c in retrieval_candidates.gather(conn, tmp_path, eng_fail, scope="all")}
        if "pkg/binding/extra_test.go" in cands_fail:
            assert cands_fail["pkg/binding/extra_test.go"].graph_relation != "TESTS"
