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
