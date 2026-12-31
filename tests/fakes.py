"""The scripts in the SNPs_buddy folder next to ai_buddy, and invented prices. Never an API call."""

from datetime import datetime, timezone
from decimal import Decimal
import unittest

from ai_buddy.budget import Rates, open_lab_month
from ai_buddy.catalog import CatalogError, DEFAULT_REPO
from ai_buddy.library import load_catalog

# The tests read the current scripts, so a change in SNPs_buddy that ai_buddy misses makes one fail.
try:
    SNAPSHOT = load_catalog()
except CatalogError:
    SNAPSHOT = None
needs_scripts = unittest.skipUnless(SNAPSHOT, f"requires SNPs_buddy in {DEFAULT_REPO}")
# One token costs a millionth of a dollar, so the token counts below are amounts.
TEST_RATES = Rates("claude-test", Decimal(1), Decimal(1))


def lab_budget(folder, available=Decimal(100)):
    path = folder / "lab.sqlite3"
    open_lab_month(path, datetime.now(timezone.utc).strftime("%Y-%m"), available=available)
    return path
