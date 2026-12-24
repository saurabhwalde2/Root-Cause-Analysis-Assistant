"""The Gemini adapter turns SDK and network errors into rca.errors types (no internet used)."""

import socket
import threading
from types import SimpleNamespace

import httpx
import pytest
from google.genai import errors as genai_errors

from rca.errors import LLMModelNotFound, LLMRequestRejected, LLMServerError, LLMTimeout
from rca.llm.gemini_client import GeminiClient


def client_raising(exc: Exception) -> GeminiClient:
    """A GeminiClient whose SDK call raises `exc` instead of going to the network."""

    def generate_content(**_: object) -> None:
        raise exc

    client = GeminiClient(api_key="test-key", timeout_s=1)
    client._client = SimpleNamespace(models=SimpleNamespace(generate_content=generate_content))
    return client


def call(client: GeminiClient) -> None:
    """One plain generate call."""
    client.generate(model="m", system="s", contents=["c"], schema=None, thinking="low")


@pytest.mark.parametrize(
    ("raised", "expected"),
    [
        (httpx.ConnectError("no route to host"), LLMServerError),
        (httpx.RemoteProtocolError("connection reset"), LLMServerError),
        (httpx.ReadTimeout("slow"), LLMTimeout),  # a timeout is a TransportError too
        (genai_errors.ServerError(503, {}), LLMServerError),
        (genai_errors.ClientError(400, {}), LLMRequestRejected),
        (genai_errors.ClientError(404, {}), LLMModelNotFound),
        (genai_errors.APIError(302, {}), LLMServerError),
    ],
    ids=["connect", "reset", "timeout", "5xx", "4xx", "404", "other-status"],
)
def test_sdk_and_network_errors_become_rca_errors(raised, expected) -> None:
    with pytest.raises(expected):
        call(client_raising(raised))


@pytest.mark.parametrize(
    ("server", "expected"),
    [("closed", LLMServerError), ("hangs up", LLMServerError), ("silent", LLMTimeout)],
)
def test_real_connection_failures_become_rca_errors(server, expected, monkeypatch) -> None:
    """The SDK chooses its HTTP library, so its real errors are tested, not ones made here."""
    with socket.create_server(("127.0.0.1", 0)) as listener:
        monkeypatch.setenv("NO_PROXY", "127.0.0.1")
        port = listener.getsockname()[1]
        monkeypatch.setenv("GOOGLE_GEMINI_BASE_URL", f"http://127.0.0.1:{port}")
        if server == "closed":
            listener.close()
        elif server == "hangs up":
            threading.Thread(target=lambda: listener.accept()[0].close(), daemon=True).start()
        # Windows needs about 2 s to refuse a connection; a shorter limit would be a timeout.
        client = GeminiClient(api_key="test-key", timeout_s=1 if server == "silent" else 10)
        with pytest.raises(expected):
            call(client)
