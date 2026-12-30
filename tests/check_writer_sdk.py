"""Optional writer-environment check with the real SDK and no outbound connections."""

import json
import os
import unittest
from unittest.mock import patch

from ai_buddy.client import hosted_client
from tests.fakes import PrivatePilot, TEST_RATES, sample_patch


class WriterSDK(PrivatePilot):
    def exercise(self, status):
        requests = []
        response = {
            "id": "msg_example", "model": TEST_RATES.model, "role": "assistant", "type": "message",
            "content": [{"type": "text", "text": sample_patch(self.source)}],
            "stop_reason": "end_turn", "stop_sequence": None,
            "usage": {"input_tokens": 100, "output_tokens": 700},
        }

        def answer(request):
            requests.append((str(request.url), json.loads(request.read())))
            if request.url.path == "/v1/messages/count_tokens":
                return httpx2.Response(200, json={"input_tokens": 100})
            if status == 307:
                return httpx2.Response(307, headers={"Location": "https://example.invalid/blocked"})
            if status != 200:
                return httpx2.Response(status, json={"type": "error", "error": {
                    "type": "api_error", "message": "invented failure"}})
            return httpx2.Response(200, json=response)

        with (patch.dict(os.environ, {"ANTHROPIC_API_KEY": "invented",
                                      "ANTHROPIC_BASE_URL": "https://example.invalid"}, clear=True),
              patch("socket.socket.connect", side_effect=AssertionError("network disabled")) as connect,
              patch("socket.getaddrinfo", side_effect=AssertionError("DNS disabled")) as resolve):
            import httpx2
            transport = httpx2.MockTransport(answer)
            with (patch.object(httpx2.HTTPTransport, "handle_request", side_effect=transport.handle_request),
                  hosted_client(authorized=True) as client):
                self.assertIsNotNone(client)
                draft = self.send(client)
            connect.assert_not_called()
            resolve.assert_not_called()
        self.assertEqual([url for url, _ in requests], [
            "https://api.anthropic.com/v1/messages/count_tokens", "https://api.anthropic.com/v1/messages"])
        count, generation = (body for _, body in requests)
        self.assertEqual(set(count), {"messages", "model"})
        self.assertEqual(generation, {**count, "max_tokens": 800})
        return draft

    def test_wire_format_and_usage(self):
        draft = self.exercise(200)
        self.assertEqual(draft.status, "received")
        self.assertEqual(self.ledger.history(self.gap.key)[0]["estimated"], 4)

    def test_no_retry_on_provider_error(self):
        self.assertEqual(self.exercise(500).status, "failed")
        self.assertIsNone(self.ledger.history(self.gap.key)[0]["estimated"])

    def test_no_redirect_to_another_destination(self):
        self.assertEqual(self.exercise(307).status, "failed")


if __name__ == "__main__":
    unittest.main()
