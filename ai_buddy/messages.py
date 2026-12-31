"""Read a reply of the Claude Messages API."""

import re

from .budget import Rates


def _usage(reply) -> dict:
    """Keep valid evidence even when a different model or a bad field prevents pricing."""
    usage = getattr(reply, "usage", None)
    model = getattr(reply, "model", None)
    fields = {"input_tokens": "input_tokens", "output_tokens": "output_tokens",
              "cache_read": "cache_read_input_tokens", "cache_created": "cache_creation_input_tokens"}
    data = {"usage_complete": True}
    if type(model) is str and re.fullmatch(r"claude-[a-z0-9.-]{1,80}", model):
        data["returned_model"] = model
    for key, name in fields.items():
        value = getattr(usage, name, None)
        if value is None and key in ("cache_read", "cache_created"):
            continue
        if type(value) is int and 0 <= value <= 1_000_000_000:
            data[key] = value
        else:
            data["usage_complete"] = False
    if not data.get("input_tokens") or not data.get("output_tokens"):
        data["usage_complete"] = False
    return data


def _text(reply, rates: Rates, limit: int = 8192) -> str:
    # Current models think by default and put those blocks before the text.
    blocks = getattr(reply, "content", None)
    if isinstance(blocks, list):
        blocks = [block for block in blocks
                  if getattr(block, "type", None) not in ("thinking", "redacted_thinking")]
    if (getattr(reply, "type", None) != "message" or getattr(reply, "role", None) != "assistant"
            or getattr(reply, "stop_reason", None) != "end_turn"
            or getattr(reply, "model", None) != rates.model
            or not isinstance(blocks, list) or len(blocks) != 1
            or getattr(blocks[0], "type", None) != "text"):
        raise ValueError("Incomplete or unexpected Messages response.")
    text = getattr(blocks[0], "text", None)
    if not isinstance(text, str) or not text.strip() or len(text) > limit:
        raise ValueError("Empty or oversized reply.")
    return text
