from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from decimal import Decimal as D, localcontext
from pathlib import Path
import json
import tempfile
import unittest

from ai_buddy.budget import Gap, Ledger, Rates
from ai_buddy.carriers import CarrierRequest
from ai_buddy.queue import enqueue
from ai_buddy.pilot import DepthRequest
from tests.test_cli import SNAPSHOT


def gap(threshold=10, empty="NA"):
    return Gap.confirm(SNAPSHOT, DepthRequest(threshold, "ignore", "observed"), empty=empty)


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
        return self.ledger.reserve(task, cap=D(total) - D("0.10"), margin=D("0.10"), correction_of=correction)

    def test_thresholds_include_the_margin(self):
        for i, total in enumerate(["5", "5.01", "10", "10.01"]):
            task = gap(i + 1)
            result = self.reserve(task, total)
            self.assertEqual(result.projected, D(total))
            if i == 0:
                self.assertEqual(result.status, "reserved")
            elif i < 3:
                self.assertEqual(result.status, "approval_required")
                self.ledger.record_approval(task.key, D(total))
                self.assertEqual(self.reserve(task, total).status, "reserved")
            else:
                self.ledger.record_approval(task.key, D("10"))
                self.assertEqual(self.reserve(task, total).status, "request_limit")

    def test_decimal_context_cannot_round_a_request_down(self):
        with localcontext() as context:
            context.prec = 2
            decision = self.ledger.reserve(gap(), cap=D("4.94"), margin=D("0.07"))
            self.assertEqual(decision.projected, D("5.01"))
            self.assertEqual(decision.status, "approval_required")

    def test_dedup_preserves_biology_and_base(self):
        with self.assertRaises(ValueError):
            Gap.confirm(SNAPSHOT, DepthRequest(10, "ignore", "all"))
        with self.assertRaises(ValueError):
            Gap(SNAPSHOT.revision, DepthRequest(10, "ignore", "all"), None)
        with self.assertRaises(ValueError):
            Gap.confirm(SNAPSHOT, DepthRequest(10, "ignore", "observed"))
        self.assertEqual(gap().key, gap().key)
        self.assertEqual(len({gap().key, gap(9).key, gap(empty="zero").key,
                              Gap("a" * 40, gap().request, "NA").key,
                              Gap.confirm(SNAPSHOT, DepthRequest(10, "low", "all")).key}), 5)

    def test_cumulative_fix_approval_and_rollover(self):
        task = gap()
        first = self.reserve(task, "4.10")
        self.ledger.finish(first.call_id, outcome="received", cost=D("4"), input_tokens=8, output_tokens=7)
        self.assertEqual(self.reserve(task, "2").status, "duplicate")
        self.assertEqual(self.reserve(task, "2", 99).status, "stale_correction")
        self.now = datetime(2027, 1, 1, tzinfo=timezone.utc)
        self.assertEqual(self.reserve(task, "0.90", first.call_id).status, "balance_unknown")
        self.month("6")
        denied = self.reserve(task, "2", first.call_id)
        self.assertEqual((denied.status, denied.projected), ("approval_required", D("6.10")))
        self.ledger.record_approval(task.key, D("6"))
        self.assertEqual(self.reserve(task, "2", first.call_id).status, "approval_required")
        self.ledger.record_approval(task.key, D("6.10"))
        second = self.reserve(task, "2", first.call_id)
        self.assertEqual(second.projected, D("6.10"))
        self.assertEqual(second.status, "reserved")
        with self.assertLogs("ai_buddy.budget", "WARNING") as alert:
            self.ledger.finish(second.call_id, outcome="failed", cost=D("2.50"))
        self.assertIn("estimate exceeds its reservation by $0.500000", alert.output[0])
        self.assertEqual(self.reserve(task, "3.51", second.call_id).status, "request_limit")
        self.assertEqual(self.reserve(task, "1", first.call_id).status, "stale_correction")
        rows = self.ledger.history(task.key)
        self.assertEqual([r["month"] for r in rows], ["2026-12", "2027-01"])
        self.assertEqual(rows[0]["input_tokens"], 8)
        self.assertEqual(rows[1]["estimated"], D("2.50"))
        self.assertEqual(rows[1]["committed"], D("2.50"))

    def test_estimate_cannot_release_monthly_hold_before_billing(self):
        self.month(other="96")
        depth = gap()
        carriers = Gap.confirm(SNAPSHOT, CarrierRequest("diploid", "exclude"))
        rates = Rates("claude-test", D("10000"), D("10000"))
        draft = self.ledger.reserve(depth, rates=rates, estimated_input=100, max_tokens=200, margin=D("1"))
        self.assertEqual(draft.projected, D("4"))
        self.ledger.finish(draft.call_id, outcome="received", returned_model=rates.model,
                           input_tokens=100, output_tokens=200)
        self.ledger = Ledger(self.path, lambda: self.now)
        row, = self.ledger.history(depth.key)
        self.assertEqual((row["estimated"], row["committed"], row["overage"]), (D("3"), D("4"), D("0")))
        self.assertEqual(self.ledger.preflight(carriers).status, "monthly_limit")
        self.assertEqual(self.reserve(carriers, "1").status, "monthly_limit")
        self.ledger.reconcile(draft.call_id, D("4"))
        self.assertEqual(self.reserve(carriers, "1").status, "monthly_limit")
        self.assertEqual(self.ledger.history(carriers.key), [])

    def test_only_confirmed_savings_free_both_balances(self):
        task = gap()
        self.month(other="95")
        first = self.reserve(task, "4")
        self.ledger.finish(first.call_id, outcome="invalid", cost=D("3"))
        denied = self.reserve(task, "1.01", first.call_id)
        self.assertEqual((denied.status, denied.projected), ("approval_required", D("5.01")))
        self.assertEqual(self.reserve(gap(11), "1.01").status, "monthly_limit")
        self.ledger.reconcile(first.call_id, D("3"))
        corrected = self.reserve(task, "2", first.call_id)
        self.assertEqual((corrected.status, corrected.projected), ("reserved", D("5")))
        self.assertEqual(self.ledger.preflight(gap(11)).status, "monthly_limit")
        self.assertEqual([row["committed"] for row in self.ledger.history(task.key)], [D("3"), D("2")])

    def test_zero_token_counts_hold_the_call_and_retain_evidence(self):
        rates = Rates("claude-test", D("10000"), D("10000"))
        for i, (inputs, outputs) in enumerate(((0, 0), (0, 200), (100, 0))):
            task = gap(20 + i)
            call = self.ledger.reserve(task, rates=rates, estimated_input=100, max_tokens=200, margin=D("1"))
            self.ledger.finish(call.call_id, outcome="received", returned_model=rates.model,
                               input_tokens=inputs, output_tokens=outputs)
            row, = self.ledger.history(task.key)
            self.assertEqual((row["input_tokens"], row["output_tokens"]), (inputs, outputs))
            self.assertIsNone(row["estimated"])
            self.assertEqual(row["committed"], D("4"))
            self.assertEqual(self.ledger.preflight(task, call.call_id).status, "held")
            # Simulate the original pilot recording an inconsistent usage estimate.
            with self.ledger._connect() as db:
                db.execute("UPDATE calls SET estimated=0 WHERE id=?", (call.call_id,))
            self.assertEqual(self.reserve(task, "1", call.call_id).status, "held")
            self.ledger.reconcile(call.call_id, D("0"))
            self.assertEqual(self.ledger.history(task.key)[0]["committed"], D("0"))
            self.assertEqual(self.ledger.preflight(task, call.call_id).status, "estimate")

    def test_final_overage_warns_and_counts_against_both_limits(self):
        task = gap()
        self.month(other="95")
        first = self.reserve(task, "4")
        self.ledger.finish(first.call_id, outcome="invalid", cost=D("3"))
        with self.assertLogs("ai_buddy.budget", "WARNING") as alert:
            self.ledger.reconcile(first.call_id, D("5.01"))
        self.assertIn("final charge exceeds its reservation by $1.010000", alert.output[0])
        self.assertNotIn(str(self.path), alert.output[0])
        self.assertNotIn(task.key, alert.output[0])
        row, = Ledger(self.path).history(task.key)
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

    def test_timeout_unknown_cost_and_reconciliation(self):
        self.month("5")
        first = self.reserve(gap(), "4")
        with self.assertRaises(ValueError):
            self.ledger.reconcile(first.call_id, D("0"))
        with self.assertRaises(ValueError):
            self.ledger.finish(True, outcome="received", cost=D("0"))
        with self.assertRaises(ValueError):
            self.ledger.reconcile(True, D("0"))
        self.ledger.finish(first.call_id, outcome="timeout", cost=D("0"))
        self.assertEqual(self.reserve(gap(), "1", first.call_id).status, "held")
        self.assertEqual(self.reserve(gap(8), "2").status, "monthly_limit")
        self.ledger.reconcile(first.call_id, D("3.000001"))
        self.assertEqual(self.reserve(gap(8), "2").status, "monthly_limit")
        second = self.reserve(gap(8), "1.999999")
        self.assertEqual(second.status, "reserved")
        self.ledger.finish(second.call_id, outcome="invalid")
        self.assertEqual(self.reserve(gap(8), "1", second.call_id).status, "held")
        with self.assertRaises(ValueError):
            self.ledger.finish(first.call_id, outcome="failed", cost=D("0"))
        with self.assertRaises(ValueError):
            self.ledger.reconcile(first.call_id, D("0"))
        rows = self.ledger.history(gap().key)
        self.assertIsNone(rows[0]["estimated"])
        self.assertEqual(rows[0]["billed"], D("3.000001"))

    def test_no_approval_override_and_bad_estimates(self):
        self.month("5")
        task = gap()
        self.assertEqual(self.reserve(task, "6").status, "approval_required")
        self.ledger.record_approval(task.key, D("10"))
        self.assertEqual(self.reserve(task, "6").status, "monthly_limit")
        self.month("10")
        self.assertEqual(self.reserve(gap(11), "6").status, "approval_required")
        for cap in (None, D("0")):
            self.assertEqual(self.ledger.reserve(task, cap=cap, margin=D("1")).status, "estimate_missing")
        for invalid in (0.25, D("NaN"), D("Infinity"), D("-1"), D("0.0000001")):
            with self.assertRaises(ValueError):
                self.ledger.reserve(task, cap=invalid, margin=D("1"))
        with self.assertRaises(ValueError):
            self.ledger.record_approval(task.key, D("10.01"))
        self.assertEqual(self.ledger.history(task.key), [])

    def test_lab_ceiling_and_simultaneous_last_four(self):
        self.month("200", other="96")
        with ThreadPoolExecutor(max_workers=2) as pool:
            outcomes = list(pool.map(lambda i: self.reserve(gap(i), "4").status, (8, 9)))
        self.assertCountEqual(outcomes, ["reserved", "monthly_limit"])
        self.assertEqual(self.reserve(gap(11), "0.11").status, "monthly_limit")
        self.assertEqual(self.ledger.preflight(gap(12)).status, "monthly_limit")

    def test_monthly_limit_applies_to_legacy_rows_and_approvals(self):
        self.month("100", other="95")
        self.assertEqual(self.reserve(gap(), "5.01").status, "approval_required")
        self.ledger.record_approval(gap().key, D("10"))
        with self.ledger._connect() as db:
            db.execute("UPDATE months SET allowance=200000000")
        self.assertEqual(self.reserve(gap(), "5.01").status, "monthly_limit")
        self.assertEqual(self.reserve(gap(), "5.00").status, "reserved")

    def test_rebase_does_not_reset_approval_or_cost(self):
        original = gap()
        first = self.reserve(original, "4.10")
        self.ledger.finish(first.call_id, outcome="invalid", cost=D("4"))
        changed = Gap("b" * 40, original.request, original.empty)
        self.assertNotEqual(original.key, changed.key)
        self.assertEqual(self.ledger.identify(changed), original.key)
        self.assertEqual(self.ledger.preflight(changed).status, "duplicate")
        denied = self.reserve(changed, "2", first.call_id)
        self.assertEqual((denied.status, denied.projected), ("approval_required", D("6.10")))
        self.ledger.reconcile(first.call_id, D("4"))
        self.ledger.record_approval(original.key, D("6"))
        allowed = self.reserve(changed, "2", first.call_id)
        self.assertEqual((allowed.status, allowed.request_id), ("reserved", original.key))
        row = self.ledger.history(original.key)[1]
        self.assertEqual((row["match_key"], row["correction_of"]), (changed.key, first.call_id))
        self.assertNotEqual(self.ledger.identify(gap(empty="skip")), original.key)

    def test_prices_returned_usage_and_unknown_rates(self):
        rates = Rates("claude-test", D("2.50"), D("12.50"))
        self.assertEqual(rates.price(1, 0), D("0.000003"))
        call = self.ledger.reserve(gap(), rates=rates, estimated_input=10, max_tokens=500,
                                   margin=D("0.01"))
        self.assertEqual(call.projected, D("0.016275"))
        self.ledger.finish(call.call_id, outcome="invalid", cost=D("0"),
                           input_tokens=12, output_tokens=7, returned_model=rates.model)
        row = self.ledger.history(gap().key)[0]
        self.assertEqual((row["model"], row["input_rate"], row["output_rate"]),
                         ("claude-test", D("2.50"), D("12.50")))
        self.assertEqual(row["estimated"], D("0.000118"))
        unknown = self.ledger.reserve(gap(11), rates=None, estimated_input=5,
                                      max_tokens=25, margin=D("0.01"))
        self.assertEqual(unknown.status, "rates_missing")
        for task, extra in ((gap(12), {"returned_model": "claude-other"}),
                            (gap(13), {"returned_model": "claude-test", "cache_read": 20})):
            call = self.ledger.reserve(task, rates=rates, estimated_input=12, max_tokens=17,
                                       margin=D("0.01"))
            self.ledger.finish(call.call_id, outcome="received", input_tokens=5, output_tokens=7, **extra)
            self.assertEqual(self.ledger.preflight(task, call.call_id).status, "held")

    def test_queue_is_private_canonical_and_idempotent(self):
        directory = self.path.parent
        with ThreadPoolExecutor(max_workers=4) as pool:
            keys = list(pool.map(lambda _: enqueue(directory, gap()), range(8)))
        self.assertEqual(set(keys), {gap().key})
        files = list(directory.glob("*.json"))
        self.assertEqual(len(files), 1)
        self.assertEqual(json.loads(files[0].read_text()), gap().spec())
        self.assertNotIn(str(directory), files[0].read_text())
        self.assertEqual(files[0].stat().st_mode & 0o077, 0)
        files[0].write_text("untrusted")
        with self.assertRaises(ValueError):
            enqueue(directory, gap())
        self.assertEqual(files[0].read_text(), "untrusted")

    def test_existing_unbound_charge_cannot_be_bypassed_on_rebase(self):
        old = gap()
        charge = self.reserve(old, "4")
        with self.ledger._connect() as db:
            db.execute("DELETE FROM bindings")
        new = Gap("f" * 40, old.request, old.empty)
        self.assertEqual(self.reserve(new, "4").status, "migration_required")
        self.assertEqual(self.ledger.identify(old), old.key)
        self.assertEqual(self.reserve(new, "4").status, "held")
        self.ledger.finish(charge.call_id, outcome="invalid", cost=D("4"))
        projection = self.reserve(new, "2", charge.call_id)
        self.assertEqual(projection.status, "approval_required")
        self.assertEqual(projection.request_id, old.key)

    def test_register_all_prior_charges_before_new_spending(self):
        for task in (gap(7), gap(8)):
            call = self.reserve(task, "2")
            self.ledger.finish(call.call_id, outcome="invalid", cost=D("1"))
        with self.ledger._connect() as db:
            db.execute("DELETE FROM bindings")
        first = self.ledger.identify(gap(7))
        self.assertEqual(self.ledger.preflight(gap(7), 1).status, "migration_required")
        self.assertEqual(self.reserve(gap(7), "1", 1).status, "migration_required")
        self.ledger.identify(gap(8))
        self.assertEqual(self.ledger.preflight(gap(7), 1).request_id, first)
        self.assertEqual(self.ledger.preflight(gap(7), 1).status, "estimate")
