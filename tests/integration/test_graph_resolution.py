from trace_memory import project


def _write(root, files):
    for name, content in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")


def _callers(root, target):
    result = project.callers_page(root, target, limit=50)
    assert result["status"] == "ok"
    return {(row["file"], row["caller"], row["line"]) for row in result["callers"]}


def test_python_direct_imports_reexports_and_package_submodules(tmp_path):
    _write(
        tmp_path,
        {
            "pkg/__init__.py": "from .worker import run as public_run\n",
            "pkg/worker.py": "def run(): return 1\n",
            "consumer.py": (
                "import pkg.worker as alias\n"
                "import pkg.worker\n"
                "from pkg import public_run, worker\n"
                "def aliased(): return alias.run()\n"
                "def dotted(): return pkg.worker.run()\n"
                "def exported(): return public_run()\n"
                "def child(): return worker.run()\n"
                "def parent_export(): return pkg.public_run()\n"
            ),
            "pkg/peer.py": "from . import worker\n",
            "tests/test_worker.py": "from pkg import public_run\ndef test_run(): return public_run()\n",
        },
    )
    assert _callers(tmp_path, "pkg/worker.py.run") == {
        ("consumer.py", "aliased", 4),
        ("consumer.py", "dotted", 5),
        ("consumer.py", "exported", 6),
        ("consumer.py", "child", 7),
        ("consumer.py", "parent_export", 8),
        ("tests/test_worker.py", "test_run", 2),
    }
    impact = project.code_impact(tmp_path, "pkg/worker.py", depth=2, limit=10)
    assert "pkg/peer.py" in {row["path"] for row in impact["affected"]}


def test_python_package_attribute_does_not_bind_to_same_named_module(tmp_path):
    _write(
        tmp_path,
        {
            "pkg/__init__.py": "worker = object()\n",
            "pkg/worker.py": "def run(): return 1\n",
            "consumer.py": "from pkg import worker\ndef call(): return worker.run()\n",
        },
    )
    assert _callers(tmp_path, "pkg/worker.py.run") == set()


def test_python_scope_preserves_unshadowed_calls_and_local_imports(tmp_path):
    _write(
        tmp_path,
        {
            "worker.py": "def run(): return 1\n",
            "consumer.py": (
                "from worker import run\n"
                "def safe(): return run()\n"
                "def shadow(run): return run()\n"
                "def rebuilt():\n"
                "    from worker import run as local\n"
                "    return local()\n"
                "def before_import():\n"
                "    local()\n"
                "    from worker import run as local\n"
                "def outer():\n"
                "    def run(): return 2\n"
                "    return run()\n"
            ),
        },
    )
    assert _callers(tmp_path, "worker.py.run") == {
        ("consumer.py", "safe", 2),
        ("consumer.py", "rebuilt", 6),
    }
    assert _callers(tmp_path, "consumer.py.outer.run") == {("consumer.py", "outer", 12)}


def test_python_same_class_receiver_keeps_other_classes_and_rebound_receivers_separate(tmp_path):
    _write(
        tmp_path,
        {
            "service.py": (
                "class Service:\n"
                "    def send(self): return 1\n"
                "    def start(receiver): return receiver.send()\n"
                "    def replace(self, other):\n"
                "        self = other\n"
                "        return self.send()\n"
                "    @staticmethod\n"
                "    def stranger(self): return self.send()\n"
                "class Other:\n"
                "    def send(self): return 2\n"
                "    def start(self): return self.send()\n"
            )
        },
    )
    assert _callers(tmp_path, "service.py.Service.send") == {("service.py", "start", 3)}
    assert _callers(tmp_path, "service.py.Other.send") == {("service.py", "start", 11)}


def test_typescript_local_calls_and_this_keep_lexical_owners(tmp_path):
    _write(
        tmp_path,
        {
            "service.ts": (
                "function run() { return 1; }\n"
                "export function normal() { return run(); }\n"
                "export function shadowed(run: () => number) { return run(); }\n"
                "class Service {\n"
                "  send() { return 2; }\n"
                "  start() { return this.send(); }\n"
                "  arrow() { return () => this.send(); }\n"
                "  stranger() { return function () { return this.send(); }; }\n"
                "  static send() { return 3; }\n"
                "  static start() { return this.send(); }\n"
                "}\n"
                "class Other {\n"
                "  send() { return 4; }\n"
                "  start() { return this.send(); }\n"
                "}\n"
            )
        },
    )
    assert _callers(tmp_path, "service.ts.run") == {("service.ts", "normal", 2)}
    assert _callers(tmp_path, "service.ts.Other.send") == {("service.ts", "start", 14)}
    details = project.callers_page(tmp_path, "service.ts.Service.send")
    assert details["status"] == "ambiguous"
    ids = {item["line"]: item["id"] for item in details["matches"]}
    assert _callers(tmp_path, ids[5]) == {("service.ts", "start", 6), ("service.ts", "arrow", 7)}
    assert _callers(tmp_path, ids[9]) == {("service.ts", "start", 10)}


def test_typescript_constructs_runtime_classes_without_calling_types(tmp_path):
    _write(
        tmp_path,
        {
            "lib.ts": "export class Runtime {}\nexport interface Shape {}\n",
            "app.ts": (
                "import { Runtime, Shape } from './lib.js';\n"
                "export const factory = () => new Runtime();\n"
                "export const invalid = () => Shape();\n"
            ),
        },
    )
    assert _callers(tmp_path, "lib.ts.Runtime") == {("app.ts", "factory", 2)}
    assert _callers(tmp_path, "lib.ts.Shape") == set()


def test_typescript_imported_static_and_directly_constructed_receivers(tmp_path):
    _write(
        tmp_path,
        {
            "lib.ts": "export class Service {\n  static start() {}\n  #private() {}\n  send() { this.#private(); }\n}\n",
            "index.ts": "export {Service as Worker} from './lib.js';\n",
            "app.ts": (
                "import {Worker} from './index.js';\n"
                "export function start() { Worker.start(); }\n"
                "export function clear() { const item = new Worker(); item.send(); }\n"
                "export function unknown(Worker: any) { Worker.start(); }\n"
                "export function replaced() { const item = new Worker(); item.send = () => {}; item.send(); }\n"
                "export function external(item: any) { item.send(); }\n"
            ),
        },
    )
    assert _callers(tmp_path, "lib.ts.Service.start") == {("app.ts", "start", 2)}
    assert _callers(tmp_path, "lib.ts.Service.send") == {("app.ts", "clear", 3)}
    assert _callers(tmp_path, "lib.ts.Service.#private") == {("lib.ts", "send", 4)}


def test_change_impact_marks_bare_typescript_test_filenames(tmp_path):
    _write(
        tmp_path,
        {
            "src/worker.ts": "export function run() {}\n",
            "test/worker.ts": "import {run} from '../src/worker.js';\nrun();\n",
        },
    )
    result = project.code_impact(tmp_path, "src/worker.ts.run", depth=2, limit=10)
    assert [(row["path"], row["is_test"]) for row in result["affected"]] == [("test/worker.ts", True)]


def test_javascript_call_keeps_the_lexical_binding_of_a_wrapped_function(tmp_path):
    _write(
        tmp_path,
        {
            "helpers.js": (
                "const bound = createHandler();\n"
                "const count = 1;\n"
                "export function invoke() { return bound(); }\n"
                "export function shadowed(bound) { return bound(); }\n"
                "export function invalid() { return count(); }\n"
            )
        },
    )
    assert _callers(tmp_path, "helpers.js.bound") == {("helpers.js", "invoke", 3)}
    assert _callers(tmp_path, "helpers.js.count") == set()
