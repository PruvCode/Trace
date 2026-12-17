"""Build from a clean Git archive or verify an existing pair. Never publish."""
import argparse
import configparser
from email.parser import BytesParser
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile
import tomllib
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]


def git(*args):
    return subprocess.check_output(["git", *args], cwd=ROOT)


def require(ok, message):
    if not ok:
        raise ValueError(message)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def write(path, data):
    path.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf8")


def build(out):
    rev = git("rev-parse", "HEAD").decode().strip()
    require(not git("status", "--porcelain", "--untracked-files=no"), "Commit tracked edits before building.")
    with tempfile.TemporaryDirectory() as temp:
        archive = Path(temp) / "source.tar"
        source = Path(temp) / "source"
        git("archive", "--format=tar", "-o", str(archive), rev)
        with tarfile.open(archive) as tree:
            tree.extractall(source, filter="data")
        env = dict(os.environ, SOURCE_DATE_EPOCH=git("log", "-1", "--format=%ct").decode().strip(),
                   PYTHONDONTWRITEBYTECODE="1")
        subprocess.run([sys.executable, "-m", "build", "--no-isolation", "-o", str(out)],
                       cwd=source, env=env, check=True)
        inspect(source, out, rev)


def inspect(source, out, rev):
    wheel, = out.glob("*.whl")
    sdist, = out.glob("*.tar.gz")
    subprocess.run([sys.executable, "-m", "twine", "check", "--strict", str(wheel), str(sdist)], check=True)
    packages = ("trace_memory", "memory", "benchmark", "agent", "corpus")
    expected = {p.relative_to(source).as_posix(): sha(p.read_bytes())
                for package in packages for p in (source / package).rglob("*.py")}
    for helper in (source / "scripts").glob("seed_*_repo.py"):
        expected[helper.relative_to(source).as_posix()] = sha(helper.read_bytes())
    for name in ["main.js", "manifest.json", "styles.css"]:
        rel = "trace_memory/obsidian_graph_plugin/" + name
        expected[rel] = sha((source / rel).read_bytes())
    with ZipFile(wheel) as z:
        files = {n: sha(z.read(n)) for n in z.namelist()}
        meta, = [n for n in files if n.endswith(".dist-info/METADATA")]
        prefix = meta.removesuffix("METADATA")
        metadata = BytesParser().parsebytes(z.read(meta))
        config = tomllib.loads((source / "pyproject.toml").read_text(encoding="utf8"))["project"]
        require(metadata["Name"] == "trace-recall" and metadata["Author"] and metadata["Maintainer"],
                "Missing distribution identity")
        require(metadata["Description-Content-Type"].startswith("text/markdown"), "Expected Markdown")
        require(set(metadata.get_all("Project-URL")) == {f"{k}, {v}" for k, v in config["urls"].items()},
                "Project URL mismatch")
        for name in files:
            content = z.read(name)
            require(not any(marker in content for marker in (
                b"/Users/" + b"pruthvigowda/", b"-----BEGIN " + b"PRIVATE KEY-----",
                b"-----BEGIN " + b"OPENSSH PRIVATE KEY-----")), f"Private content in {name}")
        license_files = {"LICENSE", "LICENSE-MIT", "NOTICE"}
        require(config["license"] == "Apache-2.0" and set(config["license-files"]) == license_files,
                "Bad project license configuration")
        require(metadata["Name"] == config["name"] and metadata["License-Expression"] == config["license"],
                "Bad metadata")
        require(set(metadata.get_all("License-File", [])) == license_files, "License-File metadata mismatch")
        require(metadata["Requires-Python"] == ">=3.11", "Python floor mismatch")
        for name in license_files:
            require(files.get(prefix + "licenses/" + name) == sha((source / name).read_bytes()),
                    f"Wheel license mismatch: {name}")
        entry = configparser.ConfigParser()
        entry.read_string(z.read(prefix + "entry_points.txt").decode())
        require(entry["console_scripts"]["trace"] == "trace_memory.cli:main", "Wrong CLI")
        allowed = {prefix + f for f in ("entry_points.txt", "WHEEL", "METADATA",
                                        "top_level.txt", "RECORD")}
        allowed |= {prefix + "licenses/" + name for name in license_files}
        require(len(files) == len(z.namelist()) and set(files) == set(expected) | allowed,
                f"Wheel inventory mismatch {set(files) ^ (set(expected) | allowed)}")
        require(all(files[p] == h for p, h in expected.items()), "Built files differ from Git")
    with tarfile.open(sdist) as src:
        sources = {}
        for member in src:
            if member.isdir():
                continue
            name = member.name.split("/", 1)[1]
            require(member.isfile() and name not in sources, f"Unsafe source entry {name}")
            sources[name] = sha(src.extractfile(member).read())
            allowed = {"pyproject.toml", "README.md", "MANIFEST.in", "PKG-INFO",
                       "constraints.txt", "setup.cfg"} | license_files
            require(name in expected or name in allowed or name in {
                metadata["Name"].replace("-", "_") + ".egg-info/" + leaf for leaf in
                ("PKG-INFO", "SOURCES.txt", "dependency_links.txt", "entry_points.txt", "requires.txt", "top_level.txt")
            }, f"Unexpected sdist file {name}")
        require(all(sources.get(n) == h for n, h in expected.items()), "Source inventory mismatch")
        for name in license_files:
            require(sources.get(name) == sha((source / name).read_bytes()), f"Source license mismatch: {name}")
        with tarfile.open(sdist) as archive:
            pkg_info, = [m for m in archive.getmembers() if m.isfile() and m.name.count("/") == 1
                         and m.name.endswith("/PKG-INFO")]
            source_metadata = BytesParser().parsebytes(archive.extractfile(pkg_info).read())
            require(source_metadata["License-Expression"] == config["license"], "Source license expression mismatch")
            require(set(source_metadata.get_all("License-File", [])) == license_files,
                    "Source License-File metadata mismatch")
    write(out / "PACKAGE_MANIFEST.json", dict(revision=rev, name=metadata["Name"], version=metadata["Version"],
          dependencies=metadata.get_all("Requires-Dist"), wheel=files, sdist=sources,
          artifacts={p.name: dict(bytes=p.stat().st_size, sha256=sha(p.read_bytes())) for p in (wheel, sdist)}))
    (out / "SHA256SUMS").write_text("".join(f"{sha(p.read_bytes())}  {p.name}\n" for p in (wheel, sdist)), encoding="ascii")


def sbom(out, measurement):
    data = json.loads(measurement.read_text(encoding="utf8"))
    manifest = json.loads((out / "PACKAGE_MANIFEST.json").read_text())
    require(data["sha256"] == manifest["artifacts"][next(out.glob("*.whl")).name]["sha256"], "Wrong wheel")
    components = [{"type": "library", "name": n, "version": v, "purl": f"pkg:pypi/{n.lower()}@{v}"}
                  for n, v in sorted(data["packages"].items()) if n != manifest["name"]]
    write(out / "sbom.cdx.json", dict(bomFormat="CycloneDX", specVersion="1.5", version=1,
          metadata={"component": {"type": "application", "name": manifest["name"], "version": manifest["version"],
                                  "hashes": [{"alg": "SHA-256", "content": data["sha256"]}]}}, components=components))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument("--sbom-from", type=Path)
    args = parser.parse_args()
    if args.sbom_from:
        sbom(args.out, args.sbom_from)
    else:
        build(args.out.resolve())
