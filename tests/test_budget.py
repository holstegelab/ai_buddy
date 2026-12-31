from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from decimal import Decimal as D, localcontext
from pathlib import Path
import tempfile
import sqlite3
import unittest

from ai_buddy.budget import Ledger, Rates, open_lab_month
from tests.fakes import TEST_RATES


def gap(number=10):
    return f"request {number}"


def tokens(amount):
    """Input and output tokens that cost this many dollars at the test rates."""
    return int(D(amount) * 1_000_000) - 1, 1


class BudgetTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.path = Path(work.name) / "ledger.sqlite"
        self.now = datetime(2026, 12, 31, 23, 59, tzinfo=timezone.utc)
        self.ledger = Ledger(self.path, lambda: self.now)
        self.month()

    def month(self, limit="100", other="0"):
        self.ledger.set_month(self.now.strftime("%Y-%m"), allowance=D(limit), other=D(other))

    def reserve(self, task, total, correction=None):
        inputs, outputs = tokens(D(total) - D("0.10"))
        return self.ledger.reserve(task, rates=TEST_RATES, estimated_input=inputs, max_tokens=outputs,
                                   margin=D("0.10"), correction_of=correction)

    def finish(self, call, outcome, cost):
        inputs, outputs = tokens(cost)
        self.ledger.finish(call.call_id, outcome=outcome, returned_model=TEST_RATES.model,
                           input_tokens=inputs, output_tokens=outputs)

    def test_overview_says_what_to_do(self):
        self.month("20")
        self.assertIn("nothing was charged", self.ledger.overview())
        first = self.reserve("0123456789abcdef", "4.50")
        self.ledger.finish(first.call_id, outcome="timeout")
        text = self.ledger.overview()
        self.assertIn("2026-12  $4.50 of $20.00 for the month", text)
        self.assertIn("Request 01234567, 2026-12-31, 1 calls, $4.50", text)
        self.assertIn(f"ai_buddy costs --charged {first.call_id} AMOUNT", text)
        self.assertIn("ai_buddy costs --approve 01234567 10", text)
        self.ledger.reconcile(first.call_id, D("0.30"))
        self.ledger.record_approval("01234567", D("10"))
        text = self.ledger.overview()
        self.assertIn("$0.30, allowed up to $10.00", text)
        self.assertNotIn("--charged", text)
        with self.assertRaisesRegex(ValueError, "Unknown request"):
            self.ledger.record_approval("0123", D("10"))

    def test_updating_the_allowance_keeps_other_spending_until_replaced(self):
        self.month("10", other="4")
        self.ledger.set_month("2026-12", allowance=D("8"))
        self.assertEqual(self.reserve(gap(), "5").status, "monthly_limit")
        self.month("8", other="0")
        self.assertEqual(self.reserve(gap(), "5").status, "reserved")

    def test_thresholds_include_the_margin(self):
        for i, total in enumerate(["5", "5.01", "10", "10.01"]):
            task = gap(i + 1)
            result = self.reserve(task, total)
            self.assertEqual(result.projected, D(total))
            if i == 0:
                self.assertEqual(result.status, "reserved")
            elif i < 3:
                self.assertEqual(result.status, "approval_required")
                self.ledger.record_approval(task, D(total))
                self.assertEqual(self.reserve(task, total).status, "reserved")
            else:
                self.ledger.record_approval(task, D("10"))
                self.assertEqual(self.reserve(task, total).status, "request_limit")

    def test_decimal_context_cannot_round_a_request_down(self):
        with localcontext() as context:
            context.prec = 2
            decision = self.ledger.reserve(gap(), rates=TEST_RATES, estimated_input=4_939_999, max_tokens=1, margin=D("0.07"))
            self.assertEqual(decision.projected, D("5.01"))
            self.assertEqual(decision.status, "approval_required")

    def test_cumulative_fix_approval_and_rollover(self):
        task = gap()
        first = self.reserve(task, "4.10")
        self.finish(first, "received", "4")
        self.assertEqual(self.reserve(task, "2").status, "duplicate")
        self.assertEqual(self.reserve(task, "2", 99).status, "stale_correction")
        self.now = datetime(2027, 1, 1, tzinfo=timezone.utc)
        self.assertEqual(self.reserve(task, "0.90", first.call_id).status, "balance_unknown")
        self.month("6")
        denied = self.reserve(task, "2", first.call_id)
        self.assertEqual((denied.status, denied.projected), ("approval_required", D("6.10")))
        self.ledger.record_approval(task, D("6"))
        self.assertEqual(self.reserve(task, "2", first.call_id).status, "approval_required")
        self.ledger.record_approval(task, D("6.10"))
        second = self.reserve(task, "2", first.call_id)
        self.assertEqual(second.projected, D("6.10"))
        self.assertEqual(second.status, "reserved")
        with self.assertLogs("ai_buddy.budget", "WARNING") as alert:
            self.finish(second, "failed", "2.50")
        self.assertIn("estimate exceeds its reservation by $0.500000", alert.output[0])
        self.assertEqual(self.reserve(task, "3.51", second.call_id).status, "request_limit")
        self.assertEqual(self.reserve(task, "1", first.call_id).status, "stale_correction")
        rows = self.ledger.history(task)
        self.assertEqual([r["month"] for r in rows], ["2026-12", "2027-01"])
        self.assertEqual(rows[0]["input_tokens"], 3_999_999)
        self.assertEqual(rows[1]["estimated"], D("2.50"))
        self.assertEqual(rows[1]["committed"], D("2.50"))

    def test_estimate_cannot_release_monthly_hold_before_billing(self):
        self.month(other="96")
        depth, carriers = gap(), gap("carriers")
        rates = Rates("claude-test", D("10000"), D("10000"))
        draft = self.ledger.reserve(depth, rates=rates, estimated_input=100, max_tokens=200, margin=D("1"))
        self.assertEqual(draft.projected, D("4"))
        self.ledger.finish(draft.call_id, outcome="received", returned_model=rates.model,
                           input_tokens=100, output_tokens=200)
        self.ledger = Ledger(self.path, lambda: self.now)
        row, = self.ledger.history(depth)
        self.assertEqual((row["estimated"], row["committed"], row["overage"]), (D("3"), D("4"), D("0")))
        self.assertEqual(self.ledger.preflight(carriers).status, "monthly_limit")
        self.assertEqual(self.reserve(carriers, "1").status, "monthly_limit")
        self.ledger.reconcile(draft.call_id, D("4"))
        self.assertEqual(self.reserve(carriers, "1").status, "monthly_limit")
        self.assertEqual(self.ledger.history(carriers), [])

    def test_only_confirmed_savings_free_both_balances(self):
        task = gap()
        self.month(other="95")
        first = self.reserve(task, "4")
        self.finish(first, "invalid", "3")
        denied = self.reserve(task, "1.01", first.call_id)
        self.assertEqual((denied.status, denied.projected), ("approval_required", D("5.01")))
        self.assertEqual(self.reserve(gap(11), "1.01").status, "monthly_limit")
        self.ledger.reconcile(first.call_id, D("3"))
        corrected = self.reserve(task, "2", first.call_id)
        self.assertEqual((corrected.status, corrected.projected), ("reserved", D("5")))
        self.assertEqual(self.ledger.preflight(gap(11)).status, "monthly_limit")
        self.assertEqual([row["committed"] for row in self.ledger.history(task)], [D("3"), D("2")])

    def test_zero_token_counts_hold_the_call_and_retain_evidence(self):
        rates = Rates("claude-test", D("10000"), D("10000"))
        for i, (inputs, outputs) in enumerate(((0, 0), (0, 200), (100, 0))):
            task = gap(20 + i)
            call = self.ledger.reserve(task, rates=rates, estimated_input=100, max_tokens=200, margin=D("1"))
            self.ledger.finish(call.call_id, outcome="received", returned_model=rates.model,
                               input_tokens=inputs, output_tokens=outputs)
            row, = self.ledger.history(task)
            self.assertEqual((row["input_tokens"], row["output_tokens"]), (inputs, outputs))
            self.assertIsNone(row["estimated"])
            self.assertEqual(row["committed"], D("4"))
            self.assertEqual(self.ledger.preflight(task, call.call_id).status, "held")
            # An inconsistent estimate must not release the call.
            with self.ledger._connect() as db:
                db.execute("UPDATE calls SET estimated=0 WHERE id=?", (call.call_id,))
            self.assertEqual(self.reserve(task, "1", call.call_id).status, "held")
            self.ledger.reconcile(call.call_id, D("0"))
            self.assertEqual(self.ledger.history(task)[0]["committed"], D("0"))
            self.assertEqual(self.ledger.preflight(task, call.call_id).status, "estimate")

    def test_final_overage_warns_and_counts_against_both_limits(self):
        task = gap()
        self.month(other="95")
        first = self.reserve(task, "4")
        self.finish(first, "invalid", "3")
        with self.assertLogs("ai_buddy.budget", "WARNING") as alert:
            self.ledger.reconcile(first.call_id, D("5.01"))
        self.assertIn("final charge exceeds its reservation by $1.010000", alert.output[0])
        self.assertNotIn(str(self.path), alert.output[0])
        self.assertNotIn(task, alert.output[0])
        row, = Ledger(self.path).history(task)
        self.assertEqual((row["committed"], row["overage"]), (D("5.01"), D("1.01")))
        self.assertEqual(self.ledger.preflight(gap(8)).status, "monthly_limit")
        self.assertEqual(self.reserve(task, "5", first.call_id).status, "request_limit")

    def test_concurrent_duplicate_and_last_funds(self):
        task = gap()
        with ThreadPoolExecutor(max_workers=8) as pool:
            outcomes = list(pool.map(lambda _: self.reserve(task, "1").status, range(16)))
        self.assertEqual(outcomes.count("reserved"), 1)
        self.assertEqual(outcomes.count("held"), 15)
        self.month("10", other="4")
        with ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(lambda i: self.reserve(gap(i), "5").status, range(20, 28)))
        self.assertEqual(results.count("reserved"), 1)
        self.assertEqual(results.count("monthly_limit"), 7)

    def test_two_private_ledgers_compete_for_one_lab_balance(self):
        shared = self.path.with_name("lab.sqlite3")
        open_lab_month(shared, "2026-12", available=D("1"))
        with self.assertRaises(sqlite3.IntegrityError):
            open_lab_month(shared, "2026-12", available=D("100"))
        with self.assertRaises(ValueError):
            open_lab_month(shared, "2027-01", available=D("101"))
        users = [Ledger(self.path.with_name(f"user{i}.sqlite3"), lambda: self.now, shared=shared) for i in range(2)]
        for user in users:
            user.set_month("2026-12", allowance=D("20"))

        def claim(user):
            return user.reserve(gap(), rates=TEST_RATES, estimated_input=899999, max_tokens=1, margin=D("0.1"))

        with ThreadPoolExecutor(max_workers=2) as pool:
            decisions = list(pool.map(claim, users))
        statuses = [decision.status for decision in decisions]
        self.assertCountEqual(statuses, ["reserved", "monthly_limit"])
        winner = statuses.index("reserved")
        other = users[1 - winner]
        call = decisions[winner].call_id
        users[winner].finish(call, outcome="timeout")
        self.assertEqual(other.preflight(gap()).status, "monthly_limit")
        users[winner].reconcile(call, D("0"))
        self.assertEqual(other.preflight(gap()).status, "estimate")
        self.now = datetime(2027, 1, 1, tzinfo=timezone.utc)
        other.set_month("2027-01", allowance=D("20"))
        self.assertEqual(other.preflight(gap()).status, "balance_unknown")
        self.assertEqual(claim(other).status, "balance_unknown")
        self.assertEqual(other.history(gap()), [])

    def test_timeout_unknown_cost_and_reconciliation(self):
        self.month("5")
        first = self.reserve(gap(), "4")
        with self.assertRaises(ValueError):
            self.ledger.reconcile(first.call_id, D("0"))
        with self.assertRaises(ValueError):
            self.ledger.finish(True, outcome="received")
        with self.assertRaises(ValueError):
            self.ledger.reconcile(True, D("0"))
        self.finish(first, "timeout", "1")
        self.assertEqual(self.reserve(gap(), "1", first.call_id).status, "held")
        self.assertEqual(self.reserve(gap(8), "2").status, "monthly_limit")
        self.ledger.reconcile(first.call_id, D("3.000001"))
        self.assertEqual(self.reserve(gap(8), "2").status, "monthly_limit")
        second = self.reserve(gap(8), "1.999999")
        self.assertEqual(second.status, "reserved")
        self.ledger.finish(second.call_id, outcome="invalid")
        self.assertEqual(self.reserve(gap(8), "1", second.call_id).status, "held")
        with self.assertRaises(ValueError):
            self.ledger.finish(first.call_id, outcome="failed")
        with self.assertRaises(ValueError):
            self.ledger.reconcile(first.call_id, D("0"))
        rows = self.ledger.history(gap())
        self.assertIsNone(rows[0]["estimated"])
        self.assertEqual(rows[0]["billed"], D("3.000001"))

    def test_no_approval_override_and_bad_estimates(self):
        self.month("5")
        task = gap()
        self.assertEqual(self.reserve(task, "6").status, "approval_required")
        self.ledger.record_approval(task, D("10"))
        self.assertEqual(self.reserve(task, "6").status, "monthly_limit")
        self.month("10")
        self.assertEqual(self.reserve(gap(11), "6").status, "approval_required")
        for inputs, outputs, margin in ((0, 1, D("1")), (1, 0, D("1")), (None, 1, D("1")), (1, 1, D("0")),
                                        *((1, 1, bad) for bad in (0.25, D("NaN"), D("Infinity"), D("-1"), D("0.0000001")))):
            with self.assertRaises(ValueError):
                self.ledger.reserve(task, rates=TEST_RATES, estimated_input=inputs, max_tokens=outputs, margin=margin)
        with self.assertRaises(ValueError):
            self.ledger.record_approval(task, D("10.01"))
        self.assertEqual(self.ledger.history(task), [])

    def test_lab_ceiling_and_simultaneous_last_four(self):
        self.month("200", other="96")
        with ThreadPoolExecutor(max_workers=2) as pool:
            outcomes = list(pool.map(lambda i: self.reserve(gap(i), "4").status, (8, 9)))
        self.assertCountEqual(outcomes, ["reserved", "monthly_limit"])
        self.assertEqual(self.reserve(gap(11), "0.11").status, "monthly_limit")
        self.assertEqual(self.ledger.preflight(gap(12)).status, "monthly_limit")

    def test_monthly_limit_applies_to_stored_allowances_and_approvals(self):
        self.month("100", other="95")
        self.assertEqual(self.reserve(gap(), "5.01").status, "approval_required")
        self.ledger.record_approval(gap(), D("10"))
        with self.ledger._connect() as db:
            db.execute("UPDATE months SET allowance=200000000")
        self.assertEqual(self.reserve(gap(), "5.01").status, "monthly_limit")
        self.assertEqual(self.reserve(gap(), "5.00").status, "reserved")

    def test_prices_returned_usage_and_unknown_rates(self):
        rates = Rates("claude-test", D("2.50"), D("12.50"))
        self.assertEqual(rates.price(1, 0), D("0.000003"))
        call = self.ledger.reserve(gap(), rates=rates, estimated_input=10, max_tokens=500,
                                   margin=D("0.01"))
        self.assertEqual(call.projected, D("0.016275"))
        self.ledger.finish(call.call_id, outcome="invalid",
                           input_tokens=12, output_tokens=7, returned_model=rates.model)
        row = self.ledger.history(gap())[0]
        self.assertEqual((row["model"], row["input_rate"], row["output_rate"]),
                         ("claude-test", D("2.50"), D("12.50")))
        self.assertEqual(row["estimated"], D("0.000118"))
        for task, extra in ((gap(12), {"returned_model": "claude-other"}),
                            (gap(13), {"returned_model": "claude-test", "cache_read": 20})):
            call = self.ledger.reserve(task, rates=rates, estimated_input=12, max_tokens=17,
                                       margin=D("0.01"))
            self.ledger.finish(call.call_id, outcome="received", input_tokens=5, output_tokens=7, **extra)
            self.assertEqual(self.ledger.preflight(task, call.call_id).status, "held")
