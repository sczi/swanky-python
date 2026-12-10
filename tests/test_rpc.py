from sexpdata import Symbol

from swanky_python import rpc, server, swank_common
from swanky_python.swank_common import request


def test_emacs_rpc_gets_a_quick_reply(monkeypatch):
    """Emacs may reply before swank_send even returns."""
    monkeypatch.setattr(request, 'thread', True, raising=False)

    def emacs(msg):
        _ed_rpc, thread, tag, _fn = msg
        assert server.matches_waiting_event(
            [Symbol(':emacs-return'), thread, tag, [Symbol(':ok'), 42]])
    monkeypatch.setattr(swank_common, 'swank_send', emacs)

    assert rpc.emacs_rpc('some-fn') == 42
    assert swank_common.waiting_events == []
