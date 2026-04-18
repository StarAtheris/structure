"""Unit tests for package module entrypoints."""

from __future__ import annotations

import runpy
import unittest
from unittest.mock import patch


class PackageEntrypointTest(unittest.TestCase):
    """Validate module execution entrypoints."""

    def test_package_main_module_delegates_to_cli_main(self) -> None:
        with patch("pystructcheck.cli.main") as mocked_main:
            runpy.run_module("pystructcheck.__main__", run_name="__main__")

        mocked_main.assert_called_once_with()


if __name__ == "__main__":
    unittest.main()
