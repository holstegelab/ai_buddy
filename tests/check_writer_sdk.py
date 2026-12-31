"""Optional check with the real SDK and no outbound connections."""

from decimal import Decimal
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from ai_buddy.agents import ROLES, AgentError, ClaudeTeam
from ai_buddy.budget import Ledger
from ai_buddy.client import hosted_client
from tests.test_newscript import Script
from tests.fakes import lab_budget

KEY = "b" * 64


class WriterSDK(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.ledger = Ledger(Path(folder.name) / "ledger.sqlite3", shared=lab_budget(Path(folder.name)))

    def test_an_error_or_redirect_is_never_retried_or_followed(self):
        for number, status in enumerate((500, 307)):
            urls, key = [], str(number) * 64

            def answer(request):
                urls.append(str(request.url))
                if request.url.path.endswith("count_tokens"):
                    return httpx2.Response(200, json={"input_tokens": 100})
                return httpx2.Response(status, headers={"Location": "https://example.invalid/blocked"}, json={
                    "type": "error", "error": {"type": "api_error", "message": "invented failure"}})

            with (self.subTest(status=status),
                  patch.dict(os.environ, {"ANTHROPIC_API_KEY": "invented",
                                          "ANTHROPIC_BASE_URL": "https://example.invalid"}, clear=True),
                  patch("socket.socket.connect", side_effect=AssertionError("network disabled")),
                  patch("socket.getaddrinfo", side_effect=AssertionError("DNS disabled"))):
                import httpx2
                with (patch.object(httpx2.HTTPTransport, "handle_request",
                                   side_effect=httpx2.MockTransport(answer).handle_request),
                      hosted_client(authorized=True) as client):
                    team = ClaudeTeam(client, self.ledger, key, lambda *_: None, Decimal(100))
                    with self.assertRaisesRegex(AgentError, "not repeated"):
                        team.reply("code", {"request": "invented"})
                self.assertEqual(urls, ["https://api.anthropic.com/v1/messages/count_tokens",
                                        "https://api.anthropic.com/v1/messages"])
                call, = self.ledger.history(key)
                self.assertEqual((call["outcome"], call["estimated"]), ("failed", None))

    def test_every_agent_uses_one_tool_free_structured_message(self):
        bodies, script = [], Script()

        def answer(request):
            body = json.loads(request.read())
            bodies.append(body)
            if request.url.path.endswith("count_tokens"):
                return httpx2.Response(200, json={"input_tokens": 100})
            text = json.dumps(script.agent(body["system"], body["messages"][0]["content"], None, 0))
            return httpx2.Response(200, json={
                "id": "msg_example", "model": body["model"], "role": "assistant", "type": "message",
                "content": [{"type": "thinking", "thinking": "", "signature": "invented"}, {"type": "text", "text": text}],
                "stop_reason": "end_turn", "stop_sequence": None, "usage": {"input_tokens": 100, "output_tokens": 700}})

        with (patch.dict(os.environ, {"ANTHROPIC_API_KEY": "invented"}, clear=True),
              patch("socket.socket.connect", side_effect=AssertionError("network disabled"))):
            import httpx2
            with (patch.object(httpx2.HTTPTransport, "handle_request",
                               side_effect=httpx2.MockTransport(answer).handle_request),
                  hosted_client(authorized=True) as client):
                team = ClaudeTeam(client, self.ledger, KEY, lambda *_: None, Decimal(100))
                for role in ROLES:
                    self.assertEqual(set(team.reply(role, {"request": "invented"})), set(ROLES[role][1]["required"]))
        self.assertEqual(len(bodies), 2 * len(ROLES))
        for count, generation in zip(bodies[::2], bodies[1::2]):
            self.assertEqual(set(count), {"model", "system", "messages", "output_config"})
            self.assertEqual(generation, {**count, "max_tokens": 24000})


if __name__ == "__main__":
    unittest.main()
