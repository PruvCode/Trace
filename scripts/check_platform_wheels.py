"""Binary dependency resolution only. This does not execute foreign binaries."""
import json
from pathlib import Path
import subprocess
import sys

wheel = Path.cwd() / sys.argv[1]
if wheel.suffix != ".whl" or ".." in wheel.parts:
    raise SystemExit("Supply a wheel path without parent traversal")
results = []
for target in ("aarch64-apple-darwin", "x86_64-apple-darwin", "x86_64-pc-windows-msvc",
               "x86_64-unknown-linux-gnu", "aarch64-unknown-linux-gnu"):
    for version in ("3.11", "3.12", "3.13"):
        check = subprocess.run(["uv", "pip", "install", "--dry-run", "--only-binary", ":all:",
                                "--python-platform", target, "--python-version", version,
                                "--python", sys.executable, "--reinstall", str(wheel)],
                               capture_output=True, text=True, timeout=120)
        results.append(dict(target=target, python=version, resolved=not check.returncode,
                            error=check.stderr[-600:] if check.returncode else None))
print(json.dumps(results, indent=2))
sys.exit(int(any(not r["resolved"] for r in results)))
