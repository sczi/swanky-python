import ast
import asyncio
import sys
import threading
from queue import Queue
from types import SimpleNamespace

import pytest
from sexpdata import Symbol

from swanky_python import debugger, swank_common
from swanky_python.swank_common import Backtrace, python_eval, request


@pytest.fixture
def run(monkeypatch):
    """Run a function, answering each pause with the next command, then continuing.
    Returns the (reason, function, line relative to its def) of each pause."""
    def run(func, *commands):
        pauses, answers = [], iter(commands)

        def wait_in_sldb(frame, reason):
            code = frame.f_code
            pauses.append((reason, code.co_name, frame.f_lineno - code.co_firstlineno))
            return next(answers, 'continue'), frame

        monkeypatch.setattr(debugger, 'wait_in_sldb', wait_in_sldb)
        monkeypatch.setattr(sys, 'breakpointhook', debugger.breakpoint_hook)
        func()
        return pauses

    yield run
    assert debugger.Stepper.current is None
    assert sys.monitoring.get_tool(sys.monitoring.DEBUGGER_ID) is None


def double(n):
    return n * 2


def target():
    breakpoint()
    x = double(1)
    return x


def test_continue(run):
    assert run(target) == [("Breakpoint", "target", 1)]


def test_next(run):
    assert run(target, 'next', 'next', 'next') == [
        ("Breakpoint", "target", 1), ("Step", "target", 2), ("Step", "target", 3),
        ("target returned 2", "target", 3)]


def test_step_and_out(run):
    assert run(target, 'next', 'step', 'out', 'next')[2:] == [
        ("Step", "double", 1), ("double returned 2", "double", 1), ("Step", "target", 3)]


def test_abort_is_not_caught_as_exception(run):
    def swallow():
        try:
            breakpoint()
            double(1)
        except Exception:
            pytest.fail("caught")

    with pytest.raises(SystemExit):
        run(swallow, 'next', 'abort')


def test_exception_is_not_a_return(run):
    def fail():
        breakpoint()
        raise ValueError("x")

    def caller():
        with pytest.raises(ValueError):
            fail()

    reasons = [reason for reason, name, _ in run(caller, *['next'] * 3) if name == 'fail']
    assert reasons == ["Breakpoint", "Step", "Raised ValueError: x"]


def test_next_over_await(run):
    async def main():
        breakpoint()
        await asyncio.sleep(0.001)
        return 1

    assert [line for _, name, line in run(lambda: asyncio.run(main()), 'next', 'next')] == [1, 2, 3]


def test_stepping_off_the_end_of_a_thread(run):
    def in_thread():
        thread = threading.Thread(target=target)
        thread.start()
        thread.join()

    assert run(in_thread, *['next'] * 9)[-1][0] == "target returned 2"


@pytest.mark.parametrize('name, stepping', [
    ('continue', False), ('step', True), ('next', True), ('out', True), ('abort', False)])
def test_invoke_paused_restart(monkeypatch, name, stepping):
    frame, q, sent = sys._getframe(), Queue(), []
    monkeypatch.setattr(request, 'thread', 1, raising=False)
    monkeypatch.setitem(swank_common.backtraces, 1,
                        Backtrace(debugger.Paused("Step"), [frame], None, None))
    monkeypatch.setitem(debugger.restarts_for_thread, 1, q)
    monkeypatch.setattr(debugger, 'swank_send', sent.append)
    n = [restart for restart, _ in debugger.paused_restarts].index(name)
    with pytest.raises(swank_common.Abort):
        debugger.invoke_nth_restart_for_emacs(1, n)
    assert q.get_nowait() == (name, frame)
    assert sent == [[Symbol(':debug-return'), 1, 1, stepping]]
    assert not debugger.is_paused(1)


def test_no_source_is_not_an_error(monkeypatch):
    frame = eval("sys._getframe()")
    monkeypatch.setattr(request, 'thread', 1, raising=False)
    monkeypatch.setitem(swank_common.backtraces, 1,
                        Backtrace(debugger.Paused("Step"), [frame], None, None))
    assert debugger.frame_source_location(0) == [Symbol(":error"), "No source for <string>"]


def test_paused_location_is_whole_line_of_repl_input(monkeypatch):
    source = "import sys\ndef f():\n    return [sys._getframe()]\nf()[0]"
    frame = python_eval(source, {'__name__': '__main__'}, save_result=False)
    monkeypatch.setattr(request, 'thread', 1, raising=False)
    monkeypatch.setitem(swank_common.backtraces, 1,
                        Backtrace(debugger.Paused("Step"), [frame], None, None))
    _, form, start, end = debugger.frame_source_location(0)
    line = source[start['position'] - 1:end['end-position'] - 1]
    assert (form, line) == ({'source-form': source}, "return [sys._getframe()]")


def test_disassemble_marks_current_instruction(monkeypatch):
    def divide(x):
        return x / 0

    with pytest.raises(ZeroDivisionError) as e:
        divide(1)
    monkeypatch.setattr(request, 'thread', 1, raising=False)
    monkeypatch.setitem(swank_common.backtraces, 1,
                        Backtrace(e.value, [e.tb.tb_next.tb_frame], None, None))
    header, *lines = debugger.sldb_disassemble(0).splitlines()
    assert header == f"Bytecode for {divide.__qualname__}:"
    [current] = [line for line in lines if '-->' in line]
    assert 'BINARY_OP' in current


def test_disassemble_without_bytecode_aborts(monkeypatch):
    frame = SimpleNamespace(f_code=SimpleNamespace(co_name='f'), f_lasti=0)  # as in pydumpling
    monkeypatch.setattr(request, 'thread', 1, raising=False)
    monkeypatch.setitem(swank_common.backtraces, 1,
                        Backtrace(Exception(), [frame], None, None))
    with pytest.raises(swank_common.Abort, match="no bytecode for f"):
        debugger.sldb_disassemble(0)


def test_pprint_eval_in_frame_is_not_truncated(monkeypatch):
    def f():
        n = 50  # noqa: F841
        return sys._getframe()

    monkeypatch.setattr(request, 'thread', 1, raising=False)
    monkeypatch.setitem(swank_common.backtraces, 1,
                        Backtrace(debugger.Paused("Step"), [f()], None, None))
    result = debugger.pprint_eval_string_in_frame("list(range(n))", 0, None)
    assert ast.literal_eval(result) == list(range(50))


def test_assign_in_frame_without_locals():
    def no_locals():
        return sys._getframe()

    frame, globals = no_locals(), {'__name__': __name__}
    python_eval("new = 1", globals, frame.f_locals, save_result=False)
    assert 'new' not in globals
