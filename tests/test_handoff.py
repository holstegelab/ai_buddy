from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from decimal import Decimal
import os
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import yaml

from ai_buddy.base import UnsupportedBase
from ai_buddy.branch import Branch, BranchError
from ai_buddy.budget import Gap
from ai_buddy.carriers import CarrierRequest
from ai_buddy.catalog import CatalogError, ENV_FILE, PILOT, load_catalog
from ai_buddy.client import hosted_client
from ai_buddy.handoff import _message, dispatch, pending_branch, prepare
from ai_buddy.pilot import DepthRequest
from ai_buddy.queue import enqueue, read_pending
from tests.fakes import FakeClient, PrivatePilot, TEST_RATES, sample_patch


class AdapterTests(unittest.TestCase):
    def test_explicit_opt_in_and_no_automatic_retries(self):
        factory = Mock()
        sdk = SimpleNamespace(Anthropic=factory)
        http = Mock()
        with patch.dict(sys.modules, {"anthropic": sdk, "httpx2": http}), patch.dict(os.environ, {}, clear=True):
            with hosted_client(authorized=True) as client:
                self.assertIsNone(client)
            os.environ["ANTHROPIC_API_KEY"] = "invented"
            with hosted_client() as client:
                self.assertIsNone(client)
            os.environ["ANTHROPIC_CUSTOM_HEADERS"] = "Example: unexpected"
            with hosted_client(authorized=True) as client:
                self.assertIsNone(client)
            del os.environ["ANTHROPIC_CUSTOM_HEADERS"]
            factory.assert_not_called()
            with hosted_client(authorized=True) as client:
                self.assertIs(client, factory.return_value)
            factory.assert_called_once_with(api_key="invented", base_url="https://api.anthropic.com",
                                            timeout=600.0, max_retries=0, http_client=http.Client.return_value)
            http.Client.assert_called_once_with(trust_env=False, follow_redirects=False, timeout=600.0)
            factory.return_value.close.assert_called_once_with()
            factory.side_effect = OSError("private")
            with hosted_client(authorized=True) as client:
                self.assertIsNone(client)


class HandoffTests(PrivatePilot):
    def test_valid_but_unsupported_environment_stops_both_requests_before_counting(self):
        git = self.branch.git
        index = self.private / "changed.index"
        git("read-tree", self.gap.revision, index=index)
        changed = self.branch.file(self.gap.revision, ENV_FILE) + "\n"
        blob = git("hash-object", "-w", "--stdin", data=changed).strip()
        git("update-index", "--cacheinfo", "100644", blob, ENV_FILE, index=index)
        tree = git("write-tree", index=index).strip()
        revision = git("commit-tree", tree, "-p", self.gap.revision, "-m", "Synthetic environment change").strip()
        git("update-ref", "refs/heads/main", revision, "0" * 40)
        (self.private / ".git").symlink_to(self.branch.git_dir)
        pin = self.private / "reviewed.yaml"
        data = yaml.safe_load(self.pin.read_text())
        data["revision"] = revision
        data["support"][ENV_FILE] = blob
        pin.write_text(yaml.safe_dump(data))
        catalog = load_catalog(self.private, pin)
        client = FakeClient("unused")
        for request, policy in ((self.gap.request, "NA"), (CarrierRequest("diploid", "exclude"), None)):
            gap = Gap.confirm(catalog, request, empty=policy)
            branch = Branch.create(self.private, catalog, gap)
            result = dispatch(self.private, branch, self.ledger, client=client, rates=TEST_RATES,
                              max_tokens=800, margin=Decimal("0.50"), catalog_path=pin)
            self.assertEqual(result.status, "unsupported_base")
            self.assertIn("environment", result.reason)
            self.assertEqual(read_pending(self.private / "pending", gap.key, catalog), gap)
            self.assertEqual(self.ledger.history(gap.key), [])
        self.assertEqual(client.calls + client.counts, [])

    def test_recheck_base_after_count_before_reservation(self):
        client = FakeClient("unused")
        with patch("ai_buddy.handoff.check_base", side_effect=[None, UnsupportedBase("unexpected base environment")]):
            result = self.send(client)
        self.assertEqual((result.status, len(client.counts)), ("unsupported_base", 1))
        self.assertEqual(self.ledger.history(self.gap.key), [])
        self.assertFalse(client.calls)

    def test_only_reviewed_failure_categories_can_reach_the_writer(self):
        carrier = Gap.confirm(self.catalog, CarrierRequest("diploid", "exclude"))
        texts = set()
        for gap, reasons in [(self.gap, ("depth_counts", "diagnostic", "patch_format")),
                             (carrier, ("carrier_counts", "diagnostic", "patch_format", "overwrite"))]:
            for reason in reasons:
                body = prepare(self.catalog.repo, gap, correction=reason, catalog_path=self.pin)
                self.assertIn("Correction requested", body)
                self.assertEqual(_message(body)[0]["content"], body)
                self.assertNotIn(str(self.private), body)
                texts.add(body)
        self.assertEqual(len(texts), 7)
        first = self.send(FakeClient("malformed"))
        self.ledger.reconcile(first.decision.call_id, Decimal("0"))
        client = FakeClient(sample_patch(self.source))
        for reason in (None, "/example/private log", "overwrite", True, ["patch_format"]):
            result = self.send(client, correction=first.decision.call_id, reason=reason)
            self.assertEqual(result.status, "correction_reason_required")
        self.assertEqual(client.calls + client.counts, [])
        result = self.send(client, correction=first.decision.call_id, reason="patch_format")
        self.assertEqual(result.status, "received")
        self.assertIn("malformed diff", client.calls[0][2][0]["content"])
        self.assertEqual(client.calls[0][2], client.counts[0][1])

    def test_zero_counts_cannot_apply_a_nonempty_patch(self):
        client = FakeClient(sample_patch(self.source), output=0)
        client.reply.usage.input_tokens = 0
        result = self.send(client)
        self.assertEqual(result.status, "invalid")
        self.assertEqual(self.branch.tip(), self.gap.revision)
        charge, = self.ledger.history(self.gap.key)
        self.assertIsNone(charge["estimated"])
        self.assertEqual((charge["input_tokens"], charge["output_tokens"], charge["committed"]),
                         (0, 0, Decimal("5")))
        self.assertEqual(self.ledger.preflight(self.gap, result.decision.call_id).status, "held")

    def test_duplicate_permissions_and_independent_intake_copy(self):
        queue = self.private / "requester"
        queue.mkdir(mode=0o700)
        key = enqueue(queue, self.gap)
        path = queue / (key + ".json")
        self.assertEqual(enqueue(queue, self.gap), key)
        path.chmod(0o644)
        with self.assertRaisesRegex(ValueError, "0600"):
            enqueue(queue, self.gap)
        with self.assertRaisesRegex(ValueError, "0600"):
            read_pending(queue, key, self.catalog)
        path.chmod(0o600)
        accepted = pending_branch(self.catalog.repo, self.ledger, key, directory=queue, catalog_path=self.pin)
        queue.rename(self.private / "disconnected")
        reopened = pending_branch(self.catalog.repo, self.ledger, key, catalog_path=self.pin)
        self.assertEqual(accepted, reopened)
        self.assertEqual(self.ledger.history(key), [])

    def test_only_one_generation_and_inspected_public_payload(self):
        client = FakeClient(sample_patch(self.source))
        self.assertEqual(self.send(None).status, "local_only")
        self.assertEqual(self.ledger.history(self.gap.key), [])
        with ThreadPoolExecutor(max_workers=2) as pool:
            drafts = list(pool.map(self.send, [client, client]))
        self.assertEqual(len(client.calls), 1)
        self.assertEqual(sum(d.status == "received" for d in drafts), 1)
        counted = len(client.counts)
        self.assertEqual(self.send(client).status, "duplicate")
        self.assertEqual(len(client.counts), counted)
        self.assertEqual(len(client.calls), 1)
        model, maximum, messages = client.calls[0]
        self.assertEqual((model, maximum), (TEST_RATES.model, 800))
        self.assertEqual(client.counts[0], (model, messages))
        self.assertIsNot(client.counts[0][1], messages)
        self.assertEqual(messages, [{"role": "user", "content": prepare(self.catalog.repo, self.gap, catalog_path=self.pin)}])
        payload = messages[0]["content"]
        self.assertLessEqual(len(payload), 2048)
        for word in ("50.00%", "NA", "33.33%", "FORMAT/DP"):
            self.assertIn(word, payload)
        for private in (str(self.catalog.repo), str(self.private), self.source, "bgzip", ".git"):
            self.assertNotIn(private, payload)
        tip = self.branch.tip()
        self.assertEqual(self.branch.git("rev-parse", tip + "^").strip(), self.gap.revision)
        self.assertIn("observed", self.branch.file(tip, PILOT))
        self.assertEqual(self.branch.git("remote"), "")
        self.assertEqual(self.branch.git("branch", "--format=%(refname:short)").strip(), self.branch.name)
        row, = self.ledger.history(self.gap.key)
        self.assertEqual(row["estimated"], Decimal("4"))
        self.assertEqual(row["cap"] + row["margin"], Decimal("5"))
        self.assertEqual(row["returned_model"], TEST_RATES.model)
        self.assertNotIn("chr1", str(row))

    def test_no_contact_for_match_unsupported_or_malformed_request(self):
        client = FakeClient("")
        with self.assertRaises(ValueError):
            Gap.confirm(self.catalog, DepthRequest(10, "ignore", "all"))
        unsupported = Gap.confirm(self.catalog, DepthRequest(11, "ignore", "all"))
        with self.assertRaises(ValueError):
            dispatch(self.catalog.repo, replace(self.branch, gap=unsupported), self.ledger, client=client, catalog_path=self.pin)
        with patch("ai_buddy.handoff.load_catalog", side_effect=CatalogError("stale")):
            with self.assertRaises(CatalogError):
                self.send(client)
        with patch("ai_buddy.handoff.git_read", return_value="unexpected source"):
            with self.assertRaises(CatalogError):
                self.send(client)
        with patch("ai_buddy.handoff.prepare", return_value="private extra text"):
            self.assertEqual(self.send(client).status, "count_unavailable")
        self.assertEqual(client.counts + client.calls, [])
        self.assertEqual(self.ledger.history(self.gap.key), [])

    def test_blocked_estimate_and_stale_catalog_never_generate(self):
        client = FakeClient("")
        self.assertEqual(self.send(client, rates=None).status, "rates_missing")
        self.assertEqual(self.send(client, rates=Mock()).status, "rates_missing")
        self.assertEqual(self.send(client, max_tokens=None).status, "estimate_missing")
        self.assertEqual(dispatch(self.catalog.repo, self.branch, self.ledger, rates=TEST_RATES, catalog_path=self.pin,
                                  max_tokens=800, margin=Decimal("0.0000001"),
                                  client=client).status, "estimate_missing")
        self.assertEqual(dispatch(self.catalog.repo, replace(self.branch, request_id="f" * 64),
                                  self.ledger, rates=TEST_RATES, catalog_path=self.pin, max_tokens=800,
                                  margin=Decimal("0.50"), client=client).status, "stale")
        self.assertEqual(client.counts, [])
        for bad in (0, True, 12.1, None, 100001):
            client.estimate = bad
            self.assertEqual(self.send(client).status, "estimate_missing")
        client.estimate = TimeoutError("private")
        self.assertEqual(self.send(client).status, "count_unavailable")
        client.estimate = 100
        self.assertEqual(self.send(client, max_tokens=802).status, "approval_required")
        self.assertEqual(self.send(client, max_tokens=1802).status, "request_limit")
        payload = prepare(self.catalog.repo, self.gap, catalog_path=self.pin)
        with patch("ai_buddy.handoff.prepare", side_effect=[payload, CatalogError("changed")]):
            self.assertEqual(self.send(client).status, "stale")
        self.ledger.set_month("2026-12", allowance=Decimal("1000"), other=Decimal("96"))
        self.assertEqual(self.send(client).status, "monthly_limit")
        self.assertFalse(client.calls)
        self.assertEqual(self.ledger.history(self.gap.key), [])

    def test_reject_other_files_and_stale_parent(self):
        patch_text = sample_patch(self.source)
        for bad in (patch_text.replace(PILOT, "../other.py"), patch_text.replace(PILOT, "README.md"),
                    patch_text + "\n--- a/secret\n+++ b/secret\n@@ -0,0 +1 @@\n+oops\n",
                    patch_text + "\0", "prompt text\n" + patch_text, "x" * 8193, ""):
            with self.assertRaises(BranchError):
                self.branch.apply(bad, self.gap.revision)
            self.assertEqual(self.branch.tip(), self.gap.revision)
        rejected = self.send(FakeClient(patch_text.replace(PILOT, "unrelated")))
        self.assertEqual(rejected.status, "invalid")
        self.assertEqual(self.ledger.history(self.gap.key)[0]["estimated"], Decimal("4"))
        with self.assertRaises(BranchError):
            self.branch.apply(patch_text, "a" * 40)

    def test_correction_is_manual_and_budgeted(self):
        first = self.send(FakeClient(sample_patch(self.source, wrong=True)))
        self.assertEqual(first.status, "received")
        client = FakeClient(sample_patch(self.source), output=200)
        correction = first.decision.call_id
        held = self.send(client, correction=correction, reason="depth_counts", max_tokens=200)
        self.assertEqual(held.status, "approval_required")
        self.assertEqual(held.decision.projected, Decimal("7"))
        self.ledger.reconcile(correction, Decimal("4"))
        self.assertFalse(client.calls)
        self.ledger.record_approval(self.gap.key, Decimal("6"))
        fixed = self.send(client, correction=correction, reason="depth_counts", max_tokens=200)
        self.assertEqual(fixed.status, "received")
        self.assertEqual(self.branch.git("rev-parse", fixed.commit + "^").strip(), self.gap.revision)
        self.assertEqual(self.send(client, correction=correction, reason="patch_format" if correction else None).status, "stale_correction")
        self.assertEqual(len(client.calls), 1)
        self.assertIn("Correction requested", client.calls[0][2][0]["content"])
        self.assertEqual(self.ledger.history(self.gap.key)[1]["correction_of"], correction)

    def test_timeout_unknown_charge_never_auto_retry(self):
        client = FakeClient("")
        client.reply = TimeoutError("private payload")
        timed_out = self.send(client)
        self.assertEqual(timed_out.status, "timeout")
        self.assertEqual(self.send(client, correction=timed_out.decision.call_id, reason="patch_format").status, "held")
        self.assertEqual(len(client.calls), 1)
        self.assertNotIn("private", str(self.ledger.history(self.gap.key)))
        self.ledger.reconcile(timed_out.decision.call_id, Decimal("0"))
        client.reply = SimpleNamespace()
        failed = self.send(client, correction=timed_out.decision.call_id, reason="patch_format")
        self.assertEqual(failed.status, "invalid")
        self.assertEqual(self.send(client, correction=failed.decision.call_id).status, "held")
        self.assertEqual(len(client.calls), 2)
        self.assertEqual(self.branch.tip(), self.gap.revision)

    def test_confirmed_free_failure_can_send_the_original_again(self):
        client = FakeClient(sample_patch(self.source))
        client.reply = TimeoutError()
        first = self.send(client)
        good = FakeClient(sample_patch(self.source))
        self.assertEqual(self.send(good).status, "held")
        self.ledger.reconcile(first.decision.call_id, Decimal("0"))
        self.assertEqual(self.send(good).status, "received")
        self.assertNotIn("Correction", good.calls[0][2][0]["content"])
        self.assertEqual(self.send(good).status, "duplicate")
        self.assertEqual(len(good.calls), 1)

    def test_free_failure_of_a_correction_never_reopens_the_original(self):
        first = self.send(FakeClient("not a patch"))
        self.assertEqual(first.status, "invalid")
        self.ledger.reconcile(first.decision.call_id, Decimal("0.4"))
        self.ledger.record_approval(first.decision.request_id, Decimal("10"))
        broken = FakeClient("unused")
        broken.reply = TimeoutError()
        second = self.send(broken, correction=first.decision.call_id, reason="patch_format")
        self.assertEqual(second.status, "timeout")
        self.ledger.reconcile(second.decision.call_id, Decimal("0"))
        good = FakeClient(sample_patch(self.source))
        self.assertEqual(self.send(good).status, "duplicate")
        self.assertEqual(good.calls, [])
        self.assertEqual(self.send(good, correction=second.decision.call_id, reason="patch_format").status, "received")

    def test_thinking_before_the_patch_is_ignored(self):
        thinking = SimpleNamespace(type="thinking", thinking="", signature="invented")
        client = FakeClient(sample_patch(self.source))
        client.reply.content.insert(0, thinking)
        self.assertEqual(self.send(client).status, "received")

    def test_only_thinking_is_not_a_patch(self):
        client = FakeClient("unused")
        client.reply.content = [SimpleNamespace(type="thinking", thinking="", signature="invented")]
        self.assertEqual(self.send(client).status, "invalid")

    def test_bad_content_billed_but_never_applied(self):
        changes = (("stop_reason", "max_tokens"), ("role", "user"), ("type", "other"),
                   ("content", []), ("content", [SimpleNamespace(type="tool_use")]),
                   ("content", [SimpleNamespace(type="text", text="")]),
                   ("content", [SimpleNamespace(type="text", text="x" * 8193)]),
                   ("content", [SimpleNamespace(type="text", text="patch")] * 2))
        correction = None
        for field, value in changes:
            with self.subTest(field=field, value=str(value)[:20]):
                client = FakeClient(sample_patch(self.source))
                setattr(client.reply, field, value)
                failed = self.send(client, correction=correction, reason="patch_format" if correction else None)
                self.assertEqual(failed.status, "invalid")
                self.assertEqual(self.ledger.history(self.gap.key)[-1]["estimated"], Decimal("4"))
                self.assertEqual(len(client.calls), 1)
                correction = failed.decision.call_id
                self.ledger.reconcile(correction, Decimal("0"))
        self.assertEqual(self.branch.tip(), self.gap.revision)

    def test_partial_usage_or_unexpected_model_preserves_billing_evidence(self):
        correction = None
        for field, value in (("model", "claude-other"), ("model", "/private/task"),
                             ("output_tokens", -1), ("cache_read_input_tokens", False),
                             ("cache_creation_input_tokens", "bad")):
            client = FakeClient(sample_patch(self.source))
            setattr(client.reply if field == "model" else client.reply.usage, field, value)
            failed = self.send(client, correction=correction, reason="patch_format" if correction else None)
            self.assertEqual(failed.status, "invalid")
            row = self.ledger.history(self.gap.key)[-1]
            self.assertIsNone(row["estimated"])
            self.assertEqual(row["input_tokens"], 100)
            if field == "model":
                self.assertEqual(row["returned_model"], value if value.startswith("claude-") else None)
                self.assertEqual(row["output_tokens"], 700)
            self.assertNotIn("/private", str(row))
            correction = failed.decision.call_id
            self.assertEqual(self.send(client, correction=correction, reason="patch_format" if correction else None).status, "held")
            self.ledger.reconcile(correction, Decimal("0"))
        self.assertEqual(self.branch.tip(), self.gap.revision)

    def test_private_queue_and_branch_reopen_on_restart(self):
        queue = self.private / "queue"
        queue.mkdir(mode=0o700)
        key = enqueue(queue, self.gap)
        self.assertEqual(read_pending(queue, key, self.catalog), self.gap)
        with ThreadPoolExecutor(max_workers=2) as pool:
            branches = list(pool.map(lambda _: pending_branch(self.catalog.repo, self.ledger, key,
                                                              directory=queue, catalog_path=self.pin), range(2)))
        self.assertEqual(branches[0], branches[1])
        self.branch = branches[0]
        draft = self.send(FakeClient(sample_patch(self.source)))
        self.assertEqual(pending_branch(self.catalog.repo, self.ledger, key, catalog_path=self.pin).tip(), draft.commit)
        path = queue / (key + ".json")
        path.write_text(path.read_text().replace("{", '{"extra": "private",'), encoding="utf-8")
        for lookup in (key, "../unsafe"):
            with self.assertRaises(ValueError):
                read_pending(queue, lookup, self.catalog)
