"""Strict, opt-in offline rehearsal. Any missing coverage is a failed check."""

import os
from pathlib import Path
import sys
import unittest

from ai_buddy.catalog import DEFAULT_REPO


def main():
    if not (DEFAULT_REPO / ".git").exists():
        print("Missing sibling SNPs_buddy checkout. Historical and installed checks cannot run.", file=sys.stderr)
        return 2
    prefix = os.environ.get("AI_BUDDY_TEST_RUNTIME")
    if os.environ.get("AI_BUDDY_SANDBOX_TEST") != "1" or not prefix or not Path(prefix).is_dir():
        print("Set AI_BUDDY_SANDBOX_TEST=1 and AI_BUDDY_TEST_RUNTIME to a matching analysis prefix.", file=sys.stderr)
        return 2
    suite = unittest.defaultTestLoader.discover("tests", top_level_dir=".")
    result = unittest.TextTestRunner().run(suite)
    if result.skipped:
        for check, reason in result.skipped:
            print(f"Skipped {check.id()} — {reason}", file=sys.stderr)
    return 0 if result.testsRun and result.wasSuccessful() and not result.skipped else 1


if __name__ == "__main__":
    sys.exit(main())
