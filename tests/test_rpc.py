import time
from threading import Thread

import pytest
from sexpdata import Symbol

from swanky_python import rpc, server, swank_common
from swanky_python.swank_common import Abort, request


class FakeConnection:
    _closed = False

    def close(self):
        self._closed = True


@pytest.fixture
def emacs(monkeypatch):
    """Connect to a fake Emacs, whose replies to swank_send are set by the test."""
    monkeypatch.setattr(swank_common, 'connection', FakeConnection())
    monkeypatch.setattr(swank_common, 'waiting_events', [])
    monkeypatch.setattr(server, 'waiting_events', swank_common.waiting_events)
    monkeypatch.setattr(request, 'thread', True, raising=False)
    return lambda reply: monkeypatch.setattr(swank_common, 'swank_send', reply)


def test_emacs_rpc_gets_a_quick_reply(emacs):
    """Emacs may reply before swank_send even returns."""
    def reply(msg):
        _ed_rpc, thread, tag, _fn = msg
        assert server.matches_waiting_event(
            [Symbol(':emacs-return'), thread, tag, [Symbol(':ok'), 42]])
    emacs(reply)

    assert rpc.emacs_rpc('some-fn') == 42
    assert swank_common.waiting_events == []


def test_emacs_rpc_when_disconnected(emacs):
    swank_common.connection.close()
    with pytest.raises(Abort, match="not connected"):
        rpc.emacs_rpc('some-fn')
    assert swank_common.waiting_events == []


def test_failed_send_stops_waiting(emacs):
    def reply(msg):
        raise BrokenPipeError
    emacs(reply)

    with pytest.raises(BrokenPipeError):
        rpc.emacs_rpc('some-fn')
    assert swank_common.waiting_events == []


def test_disconnect_wakes_waiters(emacs):
    emacs(lambda msg: None)  # Emacs never replies
    errors = []

    def call():
        request.thread = True  # request is thread local
        try:
            rpc.emacs_rpc('some-fn')
        except Abort as e:
            errors.append(e)
    thread = Thread(target=call, daemon=True)
    thread.start()
    deadline = time.monotonic() + 1
    while not swank_common.waiting_events and time.monotonic() < deadline:
        thread.join(0.01)
    assert swank_common.waiting_events, "the call never waited on Emacs"
    swank_common.disconnect()
    thread.join(1)

    assert not thread.is_alive()
    assert "disconnected" in str(errors[0])
    assert swank_common.connection._closed
    assert swank_common.waiting_events == []


def test_output_is_dropped_when_disconnected(emacs):
    swank_common.connection.close()
    swank_common.swank_write_string("lost", None, swank_common.current_thread_id())
