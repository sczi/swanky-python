import pytest
from sexpdata import Symbol

from swanky_python import debugger, server
from swanky_python.swank_common import current_thread_id, request


@pytest.fixture
def sent(monkeypatch):
    """The messages swank sends to Emacs."""
    for name in ['module', 'thread', 'id', 'is_ai_request']:  # handle_msg sets them
        monkeypatch.setattr(request, name, getattr(request, name, None), raising=False)
    sent = []
    monkeypatch.setattr(server, 'swank_send', sent.append)
    return sent


@pytest.fixture
def handle_eval(sent, monkeypatch):
    """Have swank handle a request from Emacs, with id 7, evaluating `code`.
    `excepthook` stands in for the debugger, and by default fails if called."""
    def handle_eval(code, module='__main__', excepthook=None):
        monkeypatch.setattr(debugger, 'sys_excepthook', excepthook)
        form = [Symbol('swank:eval-region'), code, 'edited.py', 10]
        server.handle_msg([Symbol(':emacs-rex'), form, module, True, 7])
    return handle_eval


@pytest.fixture
def ai_request(sent, handle_eval):
    """Send an AI request evaluating `code`, and return its abort message."""
    def ai_request(code):
        handle_eval(code, module='ai-request:__main__')
        [(tag, result, id)] = sent
        assert (tag, id) == (Symbol(':return'), 7)
        return result['abort']
    return ai_request


def test_reply_when_debugger_fails(sent, handle_eval):
    def broken_debugger(*_args, restarts=None):
        debugger.backtraces[current_thread_id()] = 'opened'
        raise TypeError("can't show backtrace")

    handle_eval('1 / 0', excepthook=broken_debugger)
    debug_return, (tag, result, id) = sent
    assert debug_return == [Symbol(':debug-return'), current_thread_id(), 1, False]
    assert (tag, id) == (Symbol(':return'), 7)
    assert "can't show backtrace" in result['abort']
    assert current_thread_id() not in debugger.backtraces
    assert current_thread_id() not in debugger.restarts_for_thread


def test_restarts_forgotten_after_abort(sent, handle_eval):
    def abort_at_once(*_args, restarts=None):  # as if the user aborted in sldb
        debugger.restarts_for_thread[current_thread_id()].put('abort')

    handle_eval('1 / 0', excepthook=abort_at_once)
    [(tag, result, id)] = sent
    assert (tag, id) == (Symbol(':return'), 7)
    assert 'ZeroDivisionError' in result['abort']
    assert current_thread_id() not in debugger.restarts_for_thread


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
