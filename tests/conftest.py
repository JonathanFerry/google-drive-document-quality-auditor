"""The databases of the tests live for a second and need not outlast a power cut. Waiting for the
disk at each of their 33,000 commits took Windows longer than all the rest. What the program asks
for is tested in test_durability.py, without this."""

import sqlite3

import pytest


class Quick(sqlite3.Connection):
    def __enter__(self):
        if not self.in_transaction:
            super().execute("PRAGMA synchronous = OFF")
        return super().__enter__()


@pytest.fixture(autouse=True)
def no_waiting_for_the_disk(request, monkeypatch):
    if "waits_for_the_disk" in request.keywords:
        return
    real = sqlite3.connect
    monkeypatch.setattr(sqlite3, "connect", lambda *a, **k: real(*a, **{"factory": Quick, **k}))
