"""Invented examples and a local stand-in for the writer, never an API call."""

from datetime import datetime, timezone
from decimal import Decimal
from difflib import unified_diff
import os
from types import SimpleNamespace
from pathlib import Path
import tempfile
import unittest
import yaml

from ai_buddy.branch import Branch
from ai_buddy.budget import Gap, Ledger, Rates
from ai_buddy.catalog import Catalog, DEFAULT_REPO, PILOT, git_read, load_catalog
from ai_buddy.handoff import OBSERVED, dispatch


BASELINE = Path(__file__).parent / "fixtures/pilot.yaml"


def runtime():
    """Only opt-in integration checks use a separately supplied analysis environment."""
    directory = os.environ.get("AI_BUDDY_TEST_RUNTIME")
    return Path(directory) if directory else None


def sample_patch(source: str, *, wrong=False) -> str:
    """A small test diff against the public pilot. Also simulate a plausible bug."""
    candidate = source.replace("region = config.get('region')", """region = config.get('region')
denominator = config.get('denominator', 'all')
if denominator not in ('all', 'observed') or (region is not None and denominator == 'observed'):
    raise ValueError("Invalid denominator or unsupported region")
observed = int(denominator == 'observed')""", 1)
    candidate = candidate.replace("if (NR == 1) total_samples", "total_samples", 1)
    candidate = candidate.replace('if ($i != "." && $i < 10) count++',
                                  '''if ({observed} && $i == ".") total_samples--
                        if ($i != "." && $i < 10) count++''', 1)
    if wrong:
        candidate = candidate.replace('if ({observed} &&', 'if (0 &&', 1)
    candidate = candidate.replace("percent = (count / total_samples) * 100", r'''if (total_samples == 0) {{
                        printf "%s\\t%s\\t%d\\tNA\\n", $1, $2, count
                        next
                    }}
                    percent = (count / total_samples) * 100''', 1)
    return "".join(unified_diff(source.splitlines(True), candidate.splitlines(True),
                                fromfile=f"a/{PILOT}", tofile=f"b/{PILOT}"))


# Invented rates make one 100 + 700 token message cost exactly four test dollars.
TEST_RATES = Rates("claude-test", Decimal("5000"), Decimal("5000"))


class FakeClient:
    """Only the SDK methods used by the dispatcher. No CLI, tools or network."""

    def __init__(self, patch, *, output=700):
        self.messages = self
        self.counts = []
        self.calls = []
        self.estimate = 100
        self.reply = SimpleNamespace(
            type="message", role="assistant", model=TEST_RATES.model, stop_reason="end_turn",
            content=[SimpleNamespace(type="text", text=patch)],
            usage=SimpleNamespace(input_tokens=100, output_tokens=output),
        )

    def count_tokens(self, *, model, messages):
        self.counts.append((model, messages))
        if isinstance(self.estimate, BaseException):
            raise self.estimate
        return SimpleNamespace(input_tokens=self.estimate)

    def create(self, *, model, max_tokens, messages):
        self.calls.append((model, max_tokens, messages))
        if isinstance(self.reply, BaseException):
            raise self.reply
        return self.reply


@unittest.skipUnless((DEFAULT_REPO / ".git").exists(), "requires local pinned SNPs_buddy")
class PrivatePilot(unittest.TestCase):
    pin = BASELINE

    @classmethod
    def setUpClass(cls):
        # Read the historical commit even after the installed main advances.
        # Only the temporary repository gets a new ref. The final private
        # snapshot is self-contained and has no access to the shared history.
        copy = tempfile.TemporaryDirectory(prefix="invented catalog ")
        cls.addClassCleanup(copy.cleanup)
        root = Path(copy.name)
        data = yaml.safe_load(cls.pin.read_text())
        initial = Catalog(root / "historical", data["revision"], data["scripts"])
        cls.gap = Gap.confirm(initial, OBSERVED, empty="NA")
        history = Branch(initial.repo / ".git", cls.gap)
        initial.repo.mkdir(mode=0o700)
        history.git("init", "--bare", "--initial-branch=main", "--template=", str(history.git_dir))
        objects = Path(git_read(DEFAULT_REPO, "rev-parse", "--git-path", "objects").strip()).resolve()
        info = history.git_dir / "objects/info"
        info.mkdir(exist_ok=True)
        (info / "alternates").write_text(str(objects) + "\n")
        history.git("update-ref", "refs/heads/main", initial.revision, "0" * 40)
        source = load_catalog(initial.repo, cls.pin)
        snapshot = Branch.create(root, source, cls.gap)
        snapshot.git("update-ref", "refs/heads/main", source.revision, "0" * 40)
        (root / ".git").symlink_to(snapshot.git_dir, target_is_directory=True)
        cls.catalog = load_catalog(root, cls.pin)

    def setUp(self):
        work = tempfile.TemporaryDirectory(prefix="invented case ")
        self.addCleanup(work.cleanup)
        self.private = Path(work.name)
        self.branch = Branch.create(self.private, self.catalog, self.gap)
        self.source = self.branch.file(self.gap.revision, PILOT)
        self.ledger = Ledger(self.private / "mock.sqlite",
                             lambda: datetime(2026, 12, 1, tzinfo=timezone.utc))
        self.ledger.set_month("2026-12", allowance=Decimal("20"), other=Decimal("0"))

    def send(self, client, *, correction=None, reason=None, max_tokens=800, rates=TEST_RATES):
        return dispatch(self.catalog.repo, self.branch, self.ledger, rates=rates,
                        margin=Decimal("0.50"), client=client, correction_of=correction,
                        max_tokens=max_tokens, catalog_path=self.pin, correction_reason=reason)
