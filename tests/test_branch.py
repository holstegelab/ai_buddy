"""Disposable bare branches with a pinned public snapshot."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace

from ai_buddy.branch import Branch, BranchError, CODE_MESSAGE, NOTES, NOTES_MESSAGE
from ai_buddy.catalog import PILOT
from tests.fakes import PrivatePilot, sample_patch


class BranchTests(PrivatePilot):
    def test_strict_diff_and_paths(self):
        diff = sample_patch(self.source)
        for bad in (diff + "trailing explanation\n", diff + "+extra\n", diff[:-8],
                    diff.replace(PILOT, "../unsafe"), diff.replace(PILOT, NOTES),
                    diff + diff, diff.replace("denominator", "de\x1bnominator"), None):
            with self.assertRaises(BranchError):
                self.branch.apply(bad, self.gap.revision)
        self.assertEqual(self.branch.tip(), self.gap.revision)
        for text in ("", "bad\x00data", "x" * 16385):
            with self.assertRaises(BranchError):
                self.branch.add_notes(self.gap.revision, text)

    def test_rebase_preserves_private_request_name(self):
        original = "a" * 64
        branch = Branch.create(self.private, self.catalog, self.gap, request_id=original)
        self.assertEqual(branch.name, "ai-buddy/" + original[:20])
        self.assertEqual(branch.tip(), self.gap.revision)
        for bad in ("", "a" * 63, "g" * 64, "../main", 1):
            with self.assertRaises(BranchError):
                replace(branch, request_id=bad)

    def test_notes_preserved_and_rechecked_without_publishing_old_drafts(self):
        base = self.gap.revision
        wrong = self.branch.apply(sample_patch(self.source, wrong=True), base)
        old = self.branch.add_notes(wrong, "# Earlier notes\n")
        corrected = self.branch.apply(sample_patch(self.source), old)
        self.assertEqual(self.branch.git("rev-parse", corrected + "^").strip(), base)
        self.assertEqual(self.branch.file(corrected, NOTES), "# Earlier notes\n")
        self.assertFalse(self.branch.notes_current(corrected))
        with self.assertRaises(BranchError):
            self.branch.apply(sample_patch(self.source), corrected)
        with self.assertRaises(BranchError):
            self.branch.add_notes(old, "# Stale text\n")
        with self.branch.writing():
            final = self.branch.add_notes(corrected, "# Current notes\n")
        self.assertTrue(self.branch.notes_current(final))
        self.assertEqual(self.branch.file(final, PILOT), self.branch.file(corrected, PILOT))
        self.assertEqual(self.branch.file(final, NOTES), "# Current notes\n")
        history = self.branch.git("rev-list", base + ".." + final).splitlines()
        self.assertEqual(len(history), 2)
        self.assertTrue({wrong, old, corrected}.isdisjoint(history))
        self.assertFalse(self.branch.has_notes(history[1]))
        self.assertEqual(self.branch.git("log", "--format=%s", base + ".." + final).splitlines(),
                         [NOTES_MESSAGE, CODE_MESSAGE])
        self.assertIn(old, self.branch.git("reflog", "show", "--format=%H", self.branch.ref))

    def test_tampered_history_rejected_even_with_matching_tree(self):
        current = self.branch.apply(sample_patch(self.source), self.gap.revision)
        tree = self.branch.git("rev-parse", current + "^{tree}").strip()
        for opts in (("-p", current, "-m", CODE_MESSAGE),
                     ("-p", self.gap.revision, "-m", CODE_MESSAGE + "\n\nprivate text"),
                     ("-p", self.gap.revision, "-p", current, "-m", CODE_MESSAGE)):
            unexpected = self.branch.git("commit-tree", tree, *opts).strip()
            with self.assertRaises(BranchError):
                self.branch.verify_history(unexpected)
        raw = self.branch.git("cat-file", "commit", current).replace("AI Buddy", "Unapproved")
        unexpected = self.branch.git("hash-object", "-t", "commit", "-w", "--stdin", data=raw).strip()
        with self.assertRaises(BranchError):
            self.branch.verify_history(unexpected)

    def test_concurrent_writers_cannot_replace_each_other(self):
        def write(wrong):
            try:
                return self.branch.apply(sample_patch(self.source, wrong=wrong), self.gap.revision)
            except BranchError:
                return None

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(write, (False, True)))
        self.assertCountEqual(results, [self.branch.tip(), None])
        self.assertNotEqual(self.branch.tip(), self.gap.revision)
