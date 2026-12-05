"""Stubbed transport, so every test runs without credentials or network."""

from __future__ import annotations

import httpx
import pytest


class StubPluggy:
    """Records requests and serves scripted responses.

    A path queued with several responses pops one per call and then repeats the
    last, which covers both pagination and "call it twice, same answer".
    """

    def __init__(self) -> None:
        self.calls: list[httpx.Request] = []
        self.auth_calls = 0
        self.auth_status = 200
        self.auth_body: dict | None = None
        self.default = httpx.Response(200, json={"results": []})
        self._queues: dict[str, list[httpx.Response]] = {}

    def on(self, path: str, *responses: httpx.Response) -> "StubPluggy":
        self._queues.setdefault(path, []).extend(responses)
        return self

    def fail_auth(self, status: int = 401, **body: object) -> "StubPluggy":
        self.auth_status = status
        self.auth_body = dict(body)
        return self

    @property
    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self._handle)

    @property
    def data_calls(self) -> list[httpx.Request]:
        return [call for call in self.calls if call.url.path != "/auth"]

    @property
    def keys_used(self) -> list[str | None]:
        return [call.headers.get("x-api-key") for call in self.data_calls]

    def _handle(self, request: httpx.Request) -> httpx.Response:
        self.calls.append(request)
        if request.url.path == "/auth":
            self.auth_calls += 1
            body = self.auth_body if self.auth_body is not None else {"apiKey": f"key-{self.auth_calls}"}
            return httpx.Response(self.auth_status, json=body)

        queue = self._queues.get(request.url.path)
        if not queue:
            return self.default
        return queue.pop(0) if len(queue) > 1 else queue[0]


class FakeClock:
    """A monotonic clock the tests move by hand."""

    def __init__(self, now: float = 1_000.0) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


@pytest.fixture
def stub() -> StubPluggy:
    return StubPluggy()


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


@pytest.fixture(autouse=True)
def _clear_env(monkeypatch: pytest.MonkeyPatch, tmp_path_factory) -> None:
    """Keep a developer's real environment and .env out of the tests."""
    for name in ("PLUGGY_CLIENT_ID", "PLUGGY_CLIENT_SECRET", "PLUGGY_MCP_CONFIG", "MCP_MAX_ROWS"):
        monkeypatch.delenv(name, raising=False)
    # Points at a path that does not exist, so a real .env in the project cannot
    # change a test result. Tests about .env set this themselves.
    monkeypatch.setenv("PLUGGY_MCP_ENV", str(tmp_path_factory.mktemp("noenv") / "absent.env"))
