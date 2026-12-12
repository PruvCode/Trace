"""Validate untouched tasks and freeze a balanced trial plan. Does not invoke an agent."""
import argparse
import hashlib
import json
from pathlib import Path
from random import Random
from tempfile import TemporaryDirectory

from benchmark import evaluator, loader, workspace

ARMS = ("native", "trace_minilm", "graphify", "scubiee")


# Expected failures from the untouched fixtures that use exceptions or sys.exit.
EXPECTED_FAILURES = {
    "task_02_empty_user": "invalid user_id '' was accepted",
    "task_05_retry_count": "RuntimeError: boom",
    "task_03_arg_order": "ValueError: bad token",
    "task_05_exception_contract": "queue.worker.RetryableError: job failed",
    "task_01_failed_attempt": "login accepted invalid user ''",
    "task_05_cursor_rollout": "ValueError: bad cursor",
    "task_02_credential_rotation": "was accepted",
}


def prepare(root, temp, repetitions=3):
    controls, trials = [], []
    rng = Random(20261212)
    for path in sorted((root / "tasks").glob("[ABCD]_*/task_*/task.yaml")):
        task = loader.load_task(path.parent, root)
        fixture = root / task.fixture
        workspace.ensure_fixture(fixture)
        identifier = task.category + "/" + task.task_id
        clone = workspace.create_workspace(fixture, task.base_commit, temp / identifier)
        result = evaluator.run_evaluator(clone, task.eval_command, task.timeout_seconds)
        evidence = json.dumps(task.preseed, sort_keys=True, ensure_ascii=True).encode()
        control = dict(task=identifier, commit=task.base_commit, version=task.task_version,
                       prompt_sha256=task.prompt_sha256, evidence_sha256=hashlib.sha256(evidence).hexdigest(),
                       checks_visible="-m" in task.eval_command and "pytest" in task.eval_command,
                       exit_code=result.exit_code, timeout=result.timed_out, passed=result.success,
                       assertion_failure="AssertionError" in result.stdout + result.stderr or "assert " in result.stdout)
        expected = EXPECTED_FAILURES.get(task.task_id)
        matches = result.stderr.rstrip().endswith(expected) if expected else control["assertion_failure"]
        control["expected_failure"] = result.exit_code == 1 and matches
        controls.append(control)
        if not control["expected_failure"]:
            continue
        for trial in range(repetitions):
            for arm in rng.sample(ARMS, len(ARMS)):
                trials.append(dict(task=identifier, repetition=trial + 1, arm=arm))
    return {"controls": controls, "planned": trials}


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    with TemporaryDirectory() as temp:
        plan = prepare(Path(__file__).resolve().parents[2], Path(temp).resolve())
    args.output.write_text(json.dumps(plan, indent=2))
    print(len(plan["controls"]), "controls,", len(plan["planned"]), "planned runs")
