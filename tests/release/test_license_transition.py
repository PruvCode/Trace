"""Regression checks for TRACE's license metadata and reviewed Windows bundles."""
import importlib.util
from pathlib import Path
import tempfile
import tomllib
import unittest
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[2]
NAMES = ("LICENSE", "LICENSE-MIT", "NOTICE")


class LicenseTransitionTests(unittest.TestCase):
    def test_project_license_metadata(self):
        config = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf8"))["project"]
        self.assertEqual(config["license"], "Apache-2.0")
        self.assertEqual(set(config["license-files"]), set(NAMES))
        self.assertIn("Apache License", (ROOT / "LICENSE").read_text(encoding="utf8"))
        self.assertIn("MIT License", (ROOT / "LICENSE-MIT").read_text(encoding="utf8"))
        self.assertIn("LICENSE-MIT", (ROOT / "NOTICE").read_text(encoding="utf8"))

    def test_windows_bundle_uses_matching_reviewed_wheel_notices(self):
        spec = importlib.util.spec_from_file_location("trace_windows_build", ROOT / "packaging/windows/build.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)
            notices = path / "notices"
            notices.mkdir()
            wheel = path / "reviewed.whl"
            prefix = "trace_recall-0.1.1.dist-info/"
            with ZipFile(wheel, "w") as archive:
                metadata = "Metadata-Version: 2.4\nLicense-Expression: Apache-2.0\n"
                metadata += "".join(f"License-File: {name}\n" for name in NAMES)
                archive.writestr(prefix + "METADATA", metadata + "\n")
                for name in NAMES:
                    archive.write(ROOT / name, prefix + "licenses/" + name)
            module.copy_trace_notices(wheel, notices)
            for name in NAMES:
                self.assertEqual((notices / ("TRACE-" + name)).read_bytes(), (ROOT / name).read_bytes())
            with ZipFile(wheel, "w") as archive:
                archive.writestr(prefix + "METADATA", "License-Expression: MIT\nLicense-File: LICENSE\n")
                archive.write(ROOT / "LICENSE-MIT", prefix + "licenses/LICENSE")
            with self.assertRaisesRegex(ValueError, "license metadata"):
                module.copy_trace_notices(wheel, notices)


if __name__ == "__main__":
    unittest.main()
