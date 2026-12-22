"""Guards for the whole suite."""

import time

import pytest

_SLEEP = time.sleep


@pytest.fixture(autouse=True)
def _the_shared_sleep_is_never_replaced(monkeypatch):
    """A test that replaces `time.sleep` itself makes every background thread (timers of other tests) spin on the
    stand-in: patch the module's own name (`library.sleep`, `main.sleep`) instead. Runs before monkeypatch undoes."""
    yield
    assert time.sleep is _SLEEP, "a test replaced time.sleep for every thread; patch the module's own name instead"
