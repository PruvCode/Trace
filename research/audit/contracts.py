"""Small local contracts requiring coordinated edits. No external fixture checkout."""
from hashlib import sha256
import json
from pathlib import Path
from random import Random
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from research.audit.controls import ARMS
from research.audit.live import grade

CASES = {
    "wire": (
        "Change the public parcel format from 'mass' in kilograms to 'grams' as an integer. "
        "The packing and unpacking APIs must still accept and return kilograms respectively. "
        "Leave the internal inventory format alone.",
        {
            "pack.py": "def pack(kg):\n    return {'mass': kg}\n",
            "unpack.py": "def unpack(record):\n    return record['mass']\n",
            "inventory.py": "def stock(kg):\n    return {'mass': kg}\n",
        },
        """from pack import pack
from unpack import unpack
from inventory import stock
assert pack(1.25) == {'grams': 1250}
assert type(pack(1.25)['grams']) is int
assert unpack({'grams': 750}) == .75
assert unpack(pack(2.5)) == 2.5
assert stock(1.25) == {'mass': 1.25}""",
    ),
    "signature": (
        "Make the price calculator take a keyword-only discount in percent instead of a positional "
        "fraction. Keep the checkout API accepting a fraction and preserve receipt formatting.",
        {
            "prices.py": "def price(total, fraction):\n    return total * (1 - fraction)\n",
            "orders.py": "from prices import price\ndef checkout(total, fraction):\n    return price(total, fraction)\n",
            "receipt.py": "def display(total):\n    return f'{total:.2f}'\n",
        },
        """from prices import price
from orders import checkout
from receipt import display
from inspect import signature, Parameter
assert list(signature(price).parameters) == ['total', 'discount']
assert signature(price).parameters['discount'].kind == Parameter.KEYWORD_ONLY
assert price(200, discount=25) == 150
assert checkout(80, .25) == 60
assert checkout(100, 0) == 100
assert display(60) == '60.00'""",
    ),
}


def fixture(name, folder):
    prompt, files, checks = CASES[name]
    folder.mkdir()
    for file, code in files.items():
        (folder / file).write_text(code)
    return SimpleNamespace(prompt=prompt, preseed=None, eval_command=["python", "-c", checks], timeout_seconds=15)


def plan():
    rng = Random(20261212)
    controls, planned = [], []
    for name, case in CASES.items():
        version = sha256(json.dumps(case, sort_keys=True).encode()).hexdigest()
        controls.append(dict(task=name, version=version, expected_failure=True))
        for rep in range(1, 4):
            planned.extend(dict(task=name, repetition=rep, arm=arm) for arm in rng.sample(ARMS, len(ARMS)))
    return dict(suite="contracts", controls=controls, planned=planned)


def check_baseline():
    for name in CASES:
        with TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            task = fixture(name, root / "grader")
            fixture(name, root / "source")
            _, changes, status, counts = grade(task, root / "grader", root / "source")
            if changes or status != 1 or counts[0] or not counts[1]:
                raise ValueError(f"Unexpected baseline for {name}")


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser()
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    check_baseline()
    args.output.write_text(json.dumps(plan(), indent=2))
