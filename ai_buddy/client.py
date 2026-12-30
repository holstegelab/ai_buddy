"""Optional hosted adapter. Only an authorized dispatcher constructs this client."""

from contextlib import contextmanager
import os


@contextmanager
def hosted_client(*, authorized: bool = False):
    """Missing credentials or an unavailable SDK leave the task local."""
    if (authorized is not True or not os.environ.get("ANTHROPIC_API_KEY")
            or os.environ.get("ANTHROPIC_CUSTOM_HEADERS")):
        yield None
        return
    http = None
    try:
        from anthropic import Anthropic
        import httpx2
        http = httpx2.Client(trust_env=False, follow_redirects=False, timeout=600.0)
        client = Anthropic(api_key=os.environ["ANTHROPIC_API_KEY"],
                           base_url="https://api.anthropic.com",
                           timeout=600.0, max_retries=0, http_client=http)
    except Exception:
        if http is not None:
            http.close()
        # Never pass SDK diagnostics, request headers or credentials to a user.
        yield None
        return
    try:
        yield client
    finally:
        client.close()
