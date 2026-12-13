import sys

import pytest

from research.audit.replay import rating, score


def test_duplicate_and_line_scoring():
    row = dict(repo="demo", query="who", file="a.py", line=20, hits=[["a.py", 1, 2], ["a.py", 18, 20]])
    assert score([row, row]) == dict(n=1, first=0, top3=1, mrr3=.5)
    with pytest.raises(ValueError):
        score([row, dict(row, line=9)])
    inputs = dict.fromkeys("patches clean checks first top3 rejection impact cycles recall freshness isolation languages performance".split(), 1)
    assert rating(**inputs) == 10
    inputs["checks"] = None
    assert rating(**inputs) is None


def test_live_matrix_requires_unique_sessions_and_complete_runs():
    from research.audit.controls import ARMS
    from research.audit.score_live import arm_metrics, verify

    controls = [dict(task=str(i), expected_failure=True) for i in range(22)]
    planned = [dict(task=c["task"], repetition=i, arm=arm)
               for c in controls for i in range(1, 4) for arm in ARMS]
    plan = dict(controls=controls, planned=planned)
    rows = [row | dict(sessions=[str(i)], model="demo", prompt_hash="abc", files={"a.py": "digest"},
                       passed=True, grader=0, checks=[2, 2]) for i, row in enumerate(planned)]
    verify(plan, rows)
    local = [r | {"query": "name"} for r in rows]
    verify(plan, local)
    with pytest.raises(ValueError, match="local query"):
        verify(plan, local[:-1] + [local[-1] | {"query": "other"}])
    with pytest.raises(ValueError, match="trial ID"):
        verify(plan, local[:-1] + [local[-1] | {"sessions": []}])
    with pytest.raises(ValueError):
        verify(plan, rows[:-1])
    with pytest.raises(ValueError):
        verify(plan, rows[1:] + [rows[0]])
    with pytest.raises(ValueError):
        verify(plan, rows[:-1] + [rows[-1] | dict(sessions=["0"])])
    metrics = arm_metrics([rows[1] | dict(exit=1, stop=False, errors=[], timed_out=False, setup_s=1,
                                          seconds=3, tokens={"input": 5}, calls=[["trace_lookup_code", "completed", 40]])])
    assert (metrics["passes"], metrics["clean"], metrics["tool_runs"]) == (1, 0, 1)


def test_live_partial_credit_counts_only_finished_checks():
    from types import SimpleNamespace

    from research.audit.live import checks

    task = SimpleNamespace(eval_command=["python", "-c", "assert True\nassert False\nassert True"])
    result = SimpleNamespace(returncode=1, stderr='File "<string>", line 2')
    assert checks(task, result) == (1, 3)
    task.eval_command = ["python", "-m", "pytest"]
    result.stdout = "2 failed, 3 passed in 0.2s"
    assert checks(task, result) == (3, 5)


def test_evidence_files_stay_in_results_folder(tmp_path):
    from research.audit.score_live import evaluate

    folder = tmp_path / "results"
    folder.mkdir()
    evidence = tmp_path / "empty.jsonl"
    evidence.touch()
    try:
        (folder / "graded.jsonl").symlink_to(evidence)
    except OSError:
        pytest.skip("Creating local symlinks is unavailable")
    with pytest.raises(ValueError, match="inside the results directory"):
        evaluate(folder)


def test_multi_file_selection_and_complete_edits():
    from research.audit.local_agent import coordinated_edits, search_args, select_files

    files = {"a.py": "a", "b.py": "b", "lib/b.py": "c"}
    assert select_files("a.py\nb.py", files, 2) == ["a.py", "b.py"]
    for invalid in ("../a.py", "a.py\na.py", "a.py\nb.py\nlib/b.py", "tests/test_x.py", "a.py\nmissing.py"):
        assert select_files(invalid, files, 2) == []
    block = "```python\nx = 1\n```"
    def generate(prompts, seed, limit):
        assert len(prompts) == 1 and limit == 600
        if seed > 1:
            assert "x = 1" in prompts[0]
        return [dict(text=block, input=2, output=600 if seed > 1 else 10)]

    result, = coordinated_edits(generate, ["change"], [["a.py", "b.py"]], files, 1, 2)
    assert result["edits"] == {} and result["invalid"] and result["output"] == 610
    assert select_files("1. a.py\n2. b.py", files, 2) == ["a.py", "b.py"]
    assert search_args("trace_minilm", "x") == {"query": "x"}
    assert search_args("trace_minilm", "x", "change y")["edit_task"] == "change y"


def test_dependency_order_preserves_cycles_and_places_imports_first():
    from research.audit.local_agent import dependency_order

    files = {"caller.py": "from implementation import run", "implementation.py": "def run(): pass"}
    assert dependency_order(list(files), files) == ["implementation.py", "caller.py"]
    files["implementation.py"] = "import caller"
    assert dependency_order(list(files), files) == list(files)


def test_multi_file_matrix_cannot_mix_file_budgets_or_invent_changes():
    from research.audit import contracts
    from research.audit.score_live import verify

    plan = contracts.plan()
    versions = {r["task"]: r["version"] for r in plan["controls"]}
    rows = [r | dict(sessions=[str(i)], model="unit", prompt_hash="abc", files={}, query="demo",
                     selected=[], max_files=2, task_version=versions[r["task"]], passed=False, grader=1, checks=[0, 1])
            for i, r in enumerate(plan["planned"])]
    verify(plan, rows)
    with pytest.raises(ValueError, match="Mixed edit protocols"):
        verify(plan, [rows[0] | dict(edit_protocol="sequential-v3"), *rows[1:]])
    with pytest.raises(ValueError, match="file budget"):
        verify(plan, [rows[0] | dict(max_files=1), *rows[1:]])
    with pytest.raises(ValueError, match="multi-file"):
        verify(plan, [rows[0] | dict(files={"missing.py": "hash"}), *rows[1:]])


@pytest.mark.skipif(sys.platform != "darwin", reason="uses local macOS sandbox grader")
def test_coordinated_edits_through_isolated_grader(tmp_path):
    from types import SimpleNamespace

    from research.audit import contracts, local_agent

    contracts.check_baseline()
    plan = contracts.plan()
    for number, control in enumerate(plan["controls"]):
        row = next(r for r in plan["planned"] if r["task"] == control["task"] and r["arm"] == "native")
        if control["task"] == "wire":
            paths = ["pack.py", "unpack.py"]
            code = ["def pack(kg): return {'grams': round(kg * 1000)}", "def unpack(record): return record['grams'] / 1000"]
        else:
            paths = ["prices.py", "orders.py"]
            code = ["def price(total, *, discount): return total * (1 - discount / 100)",
                    "from prices import price\ndef checkout(total, fraction): return price(total, discount=fraction * 100)"]

        def generate(prompts, seed, limit):
            if limit == 32:
                text = "def"
            elif limit == 80:
                text = "\n".join(paths)
            else:
                position = int(seed >= 20261212 + 1000)
                if position:
                    assert code[0] in prompts[0]
                else:
                    assert all(contracts.CASES[row["task"]][1][p] in prompts[0] for p in paths)
                text = f"```python\n{code[position]}\n```"
            return [dict(text=text, input=10, output=10) for _ in prompts]

        args = SimpleNamespace(base=tmp_path, max_files=2)
        result, = local_agent.run_batch(args, generate, [row], control, number)
        assert result["passed"] and result["stop"] and set(result["files"]) == set(paths)


def test_held_out_discovery_excludes_reused_questions_and_exact_queries():
    from research.audit.replay import holdout

    row = dict(repo="demo", query="Where is the tax calculated?", kind="discover", file="tax.py", line=1)
    corpus = {"code": [row]}
    assert len(holdout(corpus, [{"code": []}])) == 64
    with pytest.raises(ValueError, match="Reused question"):
        holdout(corpus, [{"negative": [row | dict(query="WHERE is the tax   calculated!")]}])
    with pytest.raises(ValueError, match="discovery questions"):
        holdout({"code": [row | dict(kind="exact")]}, [])


def test_longmemeval_scores_only_eligible_user_sessions():
    from research.audit.longmemeval import evaluate, summarize

    row = {
        "question_id": "unit", "question_type": "single-session-user",
        "question": "Where is the garden gate?",
        "haystack_sessions": [
            [{"role": "assistant", "content": "The garden gate is orange.", "has_answer": True}],
            [{"role": "user", "content": "The garden gate is outside.", "has_answer": True}],
        ],
    }
    result = evaluate(row, vectors=False)
    assert result["targets"] == ["s1"]
    assert result["results"]["auto_unindexed"] == ["s1"]
    summary = summarize([result, dict(result, id="unit_abs"), dict(result, id="none", targets=[])])
    assert (summary["total"], summary["scored"], summary["abstentions"]) == (3, 1, 1)
    assert summary["auto_unindexed"]["any@5"] == 1
    with pytest.raises(ValueError, match="duplicate"):
        summarize([result, result])
