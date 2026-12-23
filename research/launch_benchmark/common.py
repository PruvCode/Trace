"""Shared pieces of the launch benchmark: scenarios, scoring, isolated TRACE projects and plain baselines."""

import hashlib
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
from time import perf_counter

HERE = Path(__file__).resolve().parent
SCENARIOS = HERE / "scenarios.json"
CAP = 3000  # characters; TRACE documents a 3,000-character recall limit, so the search baselines get the same
COSINE = 0.30  # fixed before the first scored run
STOP = set(
    "a an and any are as at be been by can did do does for from had has have how i if in is it its me my no not of on "
    "or our s should so t that the their them then there they this to up us was we were what when where which who why "
    "will with you your".split()
)


def load(path=SCENARIOS):
    raw = Path(path).read_bytes()
    return json.loads(raw), hashlib.sha256(raw).hexdigest()


def wilson(hits, total, z=1.96):
    if not total:
        return [None, None]
    p, d = hits / total, 1 + z * z / total
    mid = (p + z * z / (2 * total)) / d
    half = z * math.sqrt(p * (1 - p) / total + z * z / (4 * total * total)) / d
    return [round(max(0, mid - half), 3), round(min(1, mid + half), 3)]


def found(text, groups):
    low = text.lower()
    return all(any(option.lower() in low for option in group) for group in groups)


def percentile(values, q):
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, math.ceil(q * len(ordered)) - 1)]


def documents(project):
    """What a careful person could index: every current decision and every chat turn. Replaced decisions are removed."""
    decisions = project["decisions"] + [row["new"] for row in project["superseded"]]
    turns = [f"User: {u}\nAssistant: {a}" for session in project["sessions"] for u, a in session]
    return [f"Decision: {text}" for text in decisions], turns


def words(text):
    return [w for w in re.findall(r"[a-z0-9]+", text.lower()) if w not in STOP]


def bm25(docs, query, k1=1.5, b=0.75):
    bags = [words(doc) for doc in docs]
    mean = sum(map(len, bags)) / len(bags)
    scores = []
    for index, bag in enumerate(bags):
        score = 0.0
        for term in set(words(query)):
            n = sum(term in other for other in bags)
            f = bag.count(term)
            if f:
                idf = math.log(1 + (len(bags) - n + 0.5) / (n + 0.5))
                score += idf * f * (k1 + 1) / (f + k1 * (1 - b + b * len(bag) / mean))
        if score > 0:
            scores.append((-score, index))
    return [docs[i] for _, i in sorted(scores)]


class MiniLM:
    """Plain all-MiniLM-L6-v2 cosine search over the same documents, with the exact model files TRACE downloads."""

    def __init__(self, folder):
        import onnxruntime
        from tokenizers import Tokenizer

        self.session = onnxruntime.InferenceSession(str(next(Path(folder).glob("*.onnx"))))
        self.tokenizer = Tokenizer.from_file(str(Path(folder) / "tokenizer.json"))
        self.tokenizer.no_padding()
        self.tokenizer.enable_truncation(256)
        self.names = {row.name for row in self.session.get_inputs()}
        self.cache = {}

    def vector(self, text):
        import numpy

        if text not in self.cache:
            coded = self.tokenizer.encode(text)
            feed = {"input_ids": coded.ids, "attention_mask": coded.attention_mask, "token_type_ids": coded.type_ids}
            output = self.session.run(None, {k: numpy.array([v], dtype="int64") for k, v in feed.items() if k in self.names})
            mean = output[0][0].mean(axis=0) if output[0].ndim == 3 else output[0][0]
            self.cache[text] = mean / numpy.linalg.norm(mean)
        return self.cache[text]

    def search(self, docs, query):
        target = self.vector(query)
        ranked = sorted(((-float(self.vector(doc) @ target), i) for i, doc in enumerate(docs)))
        return [docs[i] for score, i in ranked if -score >= COSINE]


def fill(ranked, limit=None):
    """Whole documents in rank order until the character cap (or the document limit) is reached."""
    out = []
    for doc in ranked[:limit]:
        if sum(map(len, out)) + len(out) * 2 + len(doc) > CAP:
            break
        out.append(doc)
    return "\n\n".join(out)


class Trace:
    """One TRACE installation with its own HOME. Every call is the real command in a new process."""

    def __init__(self, python, home, work):
        self.python, self.work = str(python), Path(work)
        self.work.mkdir(parents=True, exist_ok=True)
        keep = {k: os.environ[k] for k in ("PATH", "LANG", "TMPDIR") if k in os.environ}
        self.env = {**keep, "HOME": str(home), "GIT_CONFIG_GLOBAL": "/dev/null", "PYTHONDONTWRITEBYTECODE": "0"}

    def run(self, args, cwd, stdin=None, check=True):
        start = perf_counter()
        done = subprocess.run(args, cwd=cwd, env=self.env, input=stdin, capture_output=True, text=True, timeout=120)
        if done.returncode and (check or "Traceback" in done.stderr):
            raise RuntimeError(f"{args[1:5]} failed: {done.stderr[-400:]}")
        return done.stdout if check else done.stdout + done.stderr, (perf_counter() - start) * 1000

    def cli(self, project, *args, check=True):
        return self.run([self.python, "-I", "-m", "trace_memory.cli", *args], project, check=check)

    def create(self, folder):
        shutil.rmtree(folder, ignore_errors=True)
        Path(folder).mkdir(parents=True)
        (Path(folder) / "README.md").write_text("Example project\n", encoding="utf-8")
        self.run(["git", "init", "-q"], folder)
        self.run(["git", "add", "."], folder)
        self.run(["git", "-c", "user.name=bench", "-c", "user.email=bench@example.invalid", "commit", "-qm", "start"], folder)
        self.cli(folder, "install", "--agent", "claude")

    def hook(self, project, event, session, prompt_id, text):
        body = {"hook_event_name": event, "session_id": session, "cwd": str(project), "prompt_id": prompt_id}
        body["prompt" if event == "UserPromptSubmit" else "last_assistant_message"] = text
        args = [self.python, "-I", "-m", "trace_memory.native", "hook", "claude", str(project), event]
        out, ms = self.run(args, project, json.dumps(body))
        return json.loads(out or "{}").get("hookSpecificOutput", {}).get("additionalContext", ""), ms

    def turn(self, project, session, number, user, assistant):
        context, _ = self.hook(project, "UserPromptSubmit", session, f"{session}-{number}", user)
        self.hook(project, "Stop", session, f"{session}-{number}", assistant)
        return context

    def seed(self, spec, folder):
        """Play the whole history through the hooks. Decisions are spread between the chats, in time order."""
        self.create(folder)

        def record(text, *extra):
            out, _ = self.cli(folder, "record", "--type", "decision", *extra, "--message", text)
            return str(json.loads(out)["id"])

        old = [record(row["old"]) for row in spec["superseded"]]
        waiting = list(spec["decisions"])
        for number, session in enumerate(spec["sessions"]):
            for index, (user, assistant) in enumerate(session):
                self.turn(folder, f"history-{number}", index, user, assistant)
            if waiting:
                record(waiting.pop(0))
        for text in waiting:
            record(text)
        for before, row in zip(old, spec["superseded"], strict=True):
            record(row["new"], "--supersedes", before)

    def copy(self, base, target):
        """A private copy per question, so asking one question cannot change what a later one finds."""
        shutil.rmtree(target, ignore_errors=True)
        shutil.copytree(base, target)
        for name in (".trace-service/integration-claude.json", ".claude/settings.local.json", ".mcp.json"):
            path = Path(target) / name
            path.write_text(path.read_text(encoding="utf-8").replace(str(base), str(target)), encoding="utf-8")
        return Path(target)
