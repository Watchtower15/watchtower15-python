import re
import tomllib
import unittest
from pathlib import Path

import watchtower15


class VersionTest(unittest.TestCase):
    def test_the_version_is_the_manifests(self):
        manifest = tomllib.loads((Path(__file__).resolve().parent.parent / "pyproject.toml").read_text(encoding="utf-8"))
        self.assertEqual(watchtower15.__version__, manifest["project"]["version"])

    def test_the_version_is_x_y_z(self):
        self.assertRegex(watchtower15.__version__, re.compile(r"^\d+\.\d+\.\d+$"))


if __name__ == "__main__":
    unittest.main()
