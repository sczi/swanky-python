import pytest
from sexpdata import Symbol

from swanky_python import debugger, server
from swanky_python.swank_common import current_thread_id, request


@pytest.fixture
def ai_request(monkeypatch):
    """Send an AI request evaluating `code`, and return its abort message."""
    for name in ['module', 'thread', 'id', 'is_ai_request']:  # handle_msg sets them
        monkeypatch.setattr(request, name, getattr(request, name, None), raising=False)

    def ai_request(code):
        sent = []
        monkeypatch.setattr(server, 'swank_send', sent.append)
        monkeypatch.setattr(debugger, 'sys_excepthook', None)  # fails if called
        form = [Symbol('swank:eval-region'), code, 'edited.py', 10]
        server.handle_msg([Symbol(':emacs-rex'), form, 'ai-request:__main__', True, 1])
        [(tag, result, id)] = sent
        assert (tag, id) == (Symbol(':return'), 1)
        return result['abort']
    return ai_request


def test_reply_when_debugger_fails(monkeypatch):
    for name in ['module', 'thread', 'id', 'is_ai_request']:
        monkeypatch.setattr(request, name, getattr(request, name, None), raising=False)
    sent = []
    monkeypatch.setattr(server, 'swank_send', sent.append)

    def broken_excepthook(*_args, restarts=None):
        debugger.backtraces[current_thread_id()] = 'opened'
        raise TypeError("can't show backtrace")
    monkeypatch.setattr(debugger, 'sys_excepthook', broken_excepthook)

    form = [Symbol('swank:eval-region'), '1 / 0', 'edited.py', 10]
    server.handle_msg([Symbol(':emacs-rex'), form, '__main__', True, 7])
    debug_return, (tag, result, id) = sent
    assert debug_return == [Symbol(':debug-return'), current_thread_id(), 1, False]
    assert (tag, id) == (Symbol(':return'), 7)
    assert "can't show backtrace" in result['abort']
    assert current_thread_id() not in debugger.backtraces


def test_ai_request_error_is_returned_not_debugged(ai_request):
    error = ai_request('def f():\n    return 1 / 0\nf()')
    assert error.startswith('Traceback')
    assert 'File "edited.py", line 12' in error
    assert 'File "edited.py", line 11, in f' in error
    assert error.endswith('ZeroDivisionError: division by zero\n')
    assert 'swanky_python' not in error


def test_ai_request_syntax_error_has_location(ai_request):
    error = ai_request('x = (')
    assert 'File "edited.py", line 10' in error
    assert 'SyntaxError' in error
    assert 'swanky_python' not in error
