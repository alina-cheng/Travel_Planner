"""Fixed fixtures for the acceptance tests. Acceptance tests never touch the network."""

import socket

import pytest


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    """Fail any real network connection: offline tests must use fakes and httpx.MockTransport."""

    def refuse(*args, **kwargs):
        raise RuntimeError("acceptance tests must not use the network (use httpx.MockTransport / FakeLLM)")

    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr(socket, "create_connection", refuse)
    monkeypatch.setattr(socket, "getaddrinfo", refuse)
    yield
