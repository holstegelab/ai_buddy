"""Exercise the hosted transport using in-memory HTTP responses only."""

from dataclasses import replace
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from ai_buddy.github import GitHub, Rejected, _push
from ai_buddy.publication import BODY, Publication, Publisher, REPOSITORY, TITLES


class GitHubTests(unittest.TestCase):
    def setUp(self):
        env = patch.dict(os.environ, {"AI_BUDDY_GITHUB_TOKEN": "invented"}, clear=True)
        env.start()
        self.addCleanup(env.stop)
        connection = patch("ai_buddy.github.HTTPSConnection")
        self.host = connection.start()
        self.addCleanup(connection.stop)
        self.http = self.host.return_value
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.directory = Path(tmp.name)
        self.client = GitHub(self.directory, authorized=True)
        self.publisher = Publisher(self.directory, self.client)
        self.name = "ai-buddy/" + "a" * 20
        self.pub = Publication("a" * 64, self.name, "1" * 40, "2" * 40, 17, False)
        repo = {"full_name": REPOSITORY}
        self.details = {"head": {"ref": self.name, "sha": self.pub.revision, "repo": repo},
                        "base": {"ref": "main", "sha": self.pub.base, "repo": repo},
                        "node_id": "node17", "number": 17, "draft": True, "state": "open"}

    def responses(self, *rows):
        answers = []
        for row in rows:
            response = Mock(status=row if type(row) is int else 200)
            response.read.return_value = json.dumps(row).encode()
            answers.append(response)
        self.http.getresponse.side_effect = answers

    @patch("ai_buddy.github.subprocess.run", side_effect=AssertionError("unexpected Git transport"))
    def test_disabled_and_confined_to_request_branches(self, push):
        with self.assertRaises(Rejected):
            GitHub(self.directory)
        for branch in ("main", "ai-buddy/test", "abc", "../escape"):
            with self.assertRaises(ValueError):
                self.client.open_draft(branch, "title", "body")
            with self.assertRaises(ValueError):
                self.client.push(Path("."), branch, self.pub.revision, expected=None)
        with self.assertRaises(ValueError):
            _push(Path("."), self.name, self.pub.revision, None, token="x", local=Path("/tmp"))
        with self.assertRaises(ValueError):
            self.client.open_draft(self.name, "private", "private")
        push.assert_not_called()
        self.host.assert_not_called()
        for action in ("merge", "approve"):
            self.assertFalse(hasattr(self.client, action))

    def test_get_refs_and_draft_metadata(self):
        def ref(name, sha):
            return {"ref": "refs/heads/" + name, "object": {"type": "commit", "sha": sha}}
        self.responses(404, [], self.details, [self.details], self.details,
                       ref("main", self.pub.base), ref(self.name, self.pub.revision))
        self.assertIsNone(self.client.head(self.name))
        self.assertIsNone(self.client.find(self.name))
        draft = self.client.open_draft(self.name, TITLES["low-depth"], BODY)
        self.assertEqual(self.client.find(self.name), draft)
        self.assertFalse(self.client.check(self.pub))
        self.publisher._write(self.pub)
        self.assertTrue(self.client.check(self.pub))
        self.assertTrue(draft.draft)
        self.host.assert_called_with("api.github.com", timeout=30)
        method, path, body, headers = self.http.request.call_args_list[2].args
        self.assertEqual((method, path), ("POST", "/repos/" + REPOSITORY + "/pulls"))
        self.assertTrue(json.loads(body)["draft"])
        self.assertEqual(json.loads(body)["base"], "main")
        self.assertNotIn("invented", body)
        self.assertEqual(headers["Authorization"], "Bearer invented")
        self.assertEqual(self.http.close.call_count, 7)

    def test_reject_foreign_or_malformed_responses_and_conflicts(self):
        fork = {**self.details, "head": {**self.details["head"], "repo": {"full_name": "other/repo"}}}
        self.responses([fork], [self.details, self.details], [{}], 403, 502)
        for error in (OSError, OSError, OSError, Rejected, OSError):
            with self.assertRaises(error):
                self.client.find(self.name)

    def test_edited_draft_cannot_trigger_ready_or_review(self):
        self.publisher._write(self.pub)
        with patch.object(self.client, "confirm", return_value=True):
            self.assertTrue(self.client.check(self.pub))
            self.assertFalse(self.client.check(replace(self.pub, documented=True)))
            with self.assertRaises(Rejected):
                self.client.mark_ready(17)
            with self.assertRaises(Rejected):
                self.client.request_review(17, "demo")
        self.host.assert_not_called()

    def test_ready_and_separate_review_request(self):
        self.pub = replace(self.pub, documented=True)
        self.publisher._write(self.pub)
        current = [self.details,
                   {"ref": "refs/heads/main", "object": {"type": "commit", "sha": self.pub.base}},
                   {"ref": "refs/heads/" + self.name, "object": {"type": "commit", "sha": self.pub.revision}}]
        self.responses(*current, *current, self.details, {"data": {"markPullRequestReadyForReview": {
            "pullRequest": {"id": "node17", "isDraft": False}}}},
            {**self.details, "draft": False}, {"users": []}, [],
            *current, {**self.details, "draft": False},
            {"number": 17, "requested_reviewers": [{"login": "Demo"}]},
            {"users": [{"login": "Demo"}]}, {"users": []},
            [{"user": {"login": "Demo"}, "commit_id": self.pub.revision,
              "submitted_at": "2026-01-01", "state": "COMMENTED"}])
        self.assertTrue(self.client.check(self.pub))
        self.client.mark_ready(17)
        self.assertTrue(self.client.is_ready(17))
        self.assertEqual(self.client.review_state(17, "demo", self.pub.revision), "absent")
        self.client.request_review(17, "demo")
        self.assertEqual(self.client.review_state(17, "demo", self.pub.revision), "requested")
        self.assertEqual(self.client.review_state(17, "demo", self.pub.revision), "reviewed")
        posts = [call.args for call in self.http.request.call_args_list if call.args[0] == "POST"]
        self.assertEqual(len(posts), 2)
        self.assertEqual(posts[0][1], "/graphql")
        self.assertIn("markPullRequestReadyForReview", posts[0][2])
        self.assertEqual(json.loads(posts[1][2]), {"reviewers": ["demo"]})

    def test_changed_base_or_last_moment_replacement_blocks_review(self):
        pub = replace(self.pub, documented=True)
        self.publisher._write(pub)
        self.responses({**self.details, "base": {**self.details["base"], "sha": "c" * 40}})
        self.assertFalse(self.client.confirm(pub))
        with patch.object(self.client, "confirm", return_value=True):
            self.assertTrue(self.client.check(pub))
            changed = {**self.details, "head": {**self.details["head"], "sha": "b" * 40}}
            self.responses(changed, {**changed, "draft": False})
            with self.assertRaises(Rejected):
                self.client.mark_ready(17)
            with self.assertRaises(Rejected):
                self.client.request_review(17, "demo")
        for call in self.http.request.call_args_list:
            self.assertEqual(call.args[0], "GET")

    def test_live_git_command_uses_one_lease_and_no_inherited_environment(self):
        with patch("ai_buddy.github.subprocess.run") as run:
            self.client.push(Path("/example/test.git"), self.name, self.pub.revision, expected=None)
        command = run.call_args.args[0]
        self.assertIn("--force-with-lease=refs/heads/" + self.name + ":", command)
        self.assertEqual(command[-1], self.pub.revision + ":refs/heads/" + self.name)
        self.assertNotIn("invented", str(command))
        self.assertNotIn("AI_BUDDY_GITHUB_TOKEN", run.call_args.kwargs["env"])

    def test_require_protected_human_merge_and_prior_designated_approval(self):
        pub = replace(self.pub, documented=True)
        self.publisher._write(pub)
        revision = "3" * 40
        data = {**self.details, "state": "closed", "merged": True, "draft": False,
                "merge_commit_sha": revision, "merged_by": {"type": "User"},
                "merged_at": "2026-01-01T10:00:00Z"}
        main = {"name": "main", "protected": True, "commit": {"sha": revision}}
        ref = {"ref": "refs/heads/main", "object": {"type": "commit", "sha": revision}}
        approval = {"user": {"login": "Demo", "type": "User"}, "commit_id": pub.revision,
                    "submitted_at": "2026-01-01T09:30:00Z", "state": "APPROVED"}
        self.responses(data, main, [approval], ref)
        self.assertEqual(self.client.human_merge(pub, "demo"), revision)
        for changes, protected, approvals in (
                ({"merged": False}, True, [approval]),
                ({"merged_by": {"type": "Bot"}}, True, [approval]),
                ({"merged_at": "unknown"}, True, [approval]),
                ({}, False, [approval]),
                ({}, True, []),
                ({}, True, [{**approval, "commit_id": pub.base}]),
                ({}, True, [{**approval, "user": {"type": "User", "login": "Other"}}]),
                ({}, True, [{**approval, "user": {"type": "Bot", "login": "Demo"}}]),
                ({}, True, [{**approval, "submitted_at": "2026-01-01T09:30:00"}]),
                ({}, True, [{**approval, "submitted_at": "2026-01-01T10:01:00Z"}]),
                ({}, True, [approval, {**approval, "state": "DISMISSED"}]),
                ({}, True, [approval, {**approval, "state": "CHANGES_REQUESTED"}])):
            self.responses({**data, **changes}, {**main, "protected": protected}, approvals, ref)
            with self.assertRaises(Rejected):
                self.client.human_merge(pub, "demo")
        self.assertTrue(all(call.args[0] == "GET" for call in self.http.request.call_args_list))
