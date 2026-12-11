import ast
import asyncio
import sys
import threading
from queue import Queue
from types import ModuleType, SimpleNamespace

import pytest
from sexpdata import Symbol

import swanky_python.views  # noqa: F401  registers the built-in views
from swanky_python import debugger, inspector, rpc, swank_common
from swanky_python.swank import eval_region, load_file, lookup_presented_object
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


def test_pausing_refreshes_inspector(monkeypatch):
    """Also in a thread not started by swank, where request.module isn't set."""
    thing, sent = SimpleNamespace(x=1), []

    def in_thread():
        breakpoint()
        thing.x = 2
        double(1)

    def send(message):
        sent.append(message)
        if message[0] == Symbol(':ed-rpc-no-wait'):  # the refresh comes last
            thread = threading.get_native_id()
            command = 'next' if len(shown) < 2 else 'continue'
            shown.append(inspector.inspector_state.content)
            frame = swank_common.backtraces.pop(thread).frames[0]
            debugger.restarts_for_thread[thread].put((command, frame))

    shown = []
    monkeypatch.setattr(request, 'module', __name__, raising=False)
    monkeypatch.setattr(debugger, 'is_connected', lambda: True)
    monkeypatch.setattr(debugger, 'swank_send', send)
    monkeypatch.setattr(rpc, 'swank_send', send)
    monkeypatch.setattr(sys, 'breakpointhook', debugger.breakpoint_hook)
    inspector.reset_inspector()
    inspector.inspect_object(thing)
    inspector.set_inspector_view("Raw")
    try:
        thread = threading.Thread(target=in_thread)
        thread.start()
        thread.join(10)
        assert not thread.is_alive()
    finally:
        inspector.reset_inspector()
    values = [content[content.index("x: int = ") + 1][1] for content in shown]
    assert values == ["1", "1", "2"]


@pytest.mark.parametrize('env', [None, '0'])
def test_hooks_are_restored(monkeypatch, env):
    if env is None:
        monkeypatch.delenv('PYTHONBREAKPOINT', raising=False)
    else:
        monkeypatch.setenv('PYTHONBREAKPOINT', env)
    hooks = [(sys, 'breakpointhook'), (sys, 'excepthook'), (threading, 'excepthook')]
    custom = [lambda *args: None for _ in hooks]
    for (module, name), hook in zip(hooks, custom):
        monkeypatch.setattr(module, name, hook)

    def current():
        return [getattr(module, name) for module, name in hooks]

    with debugger.hooks():
        ours = custom[0] if env else debugger.breakpoint_hook
        assert current() == [ours, debugger.sys_excepthook, debugger.excepthook]
        debugger.unset_excepthook()  # as server.stop does first
        assert current() == custom
    assert current() == custom


def test_module_frame_shows_module_name():
    frame = eval("sys._getframe()", {'sys': sys, '__name__': 'demo'})
    assert debugger.format_frame_funcall(frame) == "<module demo>"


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


@pytest.mark.parametrize('saved', [True, False])
def test_paused_location_after_evaling_edited_function(run, monkeypatch, tmp_path, saved):
    f = "def f():\n    é = 1\n    return g(é)\n"
    g = "\n\ndef g(n):\n    doubled = n * 2\n    return doubled\n"
    edited = f.replace("    é = 1", "    breakpoint()\n    é = 1")
    file = tmp_path / "edited_mod.py"
    file.write_text(f + g)
    module = ModuleType(file.stem)
    module.__file__ = str(file)
    monkeypatch.setitem(sys.modules, module.__name__, module)
    monkeypatch.setattr(request, 'module', module.__name__, raising=False)
    monkeypatch.setattr(request, 'thread', 1, raising=False)
    load_file(str(file))
    if saved:
        file.write_text(edited + g)
    eval_region(edited, str(file), 1, None, None if saved else edited + g)

    highlighted = []

    def wait_in_sldb(frame, reason):
        if frame.f_code.co_filename != str(file):
            return 'continue', frame
        with monkeypatch.context() as m:
            m.setitem(swank_common.backtraces, 1,
                      Backtrace(debugger.Paused(reason), [frame], None, None))
            _, _, start, end = debugger.frame_source_location(0)
        source = (edited + g).encode()  # as SLIME takes positions to be in bytes
        highlighted.append(source[start['position'] - 1:end['end-position'] - 1].decode())
        return 'step', frame

    monkeypatch.setattr(debugger, 'wait_in_sldb', wait_in_sldb)
    monkeypatch.setattr(sys, 'breakpointhook', debugger.breakpoint_hook)
    module.f()
    assert highlighted == ["breakpoint()", "é = 1", "return g(é)",
                           "doubled = n * 2", "return doubled",
                           "return doubled", "return g(é)"]  # having returned


def test_expression_location_after_non_ascii(monkeypatch):
    source = "# é\ndef f(x):\n    return 'éé', x / 0\nf(1)"
    with pytest.raises(ZeroDivisionError) as e:
        python_eval(source, {'__name__': '__main__'}, save_result=False)
    monkeypatch.setattr(request, 'thread', 1, raising=False)
    monkeypatch.setitem(swank_common.backtraces, 1,
                        Backtrace(e.value, [e.traceback[-1].frame.raw], None, None))
    _, _, start, end = debugger.frame_source_location(0)
    assert source.encode()[start['position'] - 1:end['end-position'] - 1] == b"x / 0"


def test_chained_exceptions_show_whole_stack(monkeypatch):
    def lookup(d):
        try:
            return d['a']
        except KeyError:
            return {}['b']

    def top():
        try:
            lookup({})
        except KeyError as e:
            raise ValueError('wrapped') from e

    with pytest.raises(ValueError) as e:
        top()
    root, *chained = debugger.exception_chain(e.value)
    assert [repr(x) for x in [root, *chained]] == ["KeyError('a')", "KeyError('b')",
                                                   "ValueError('wrapped')"]
    frames = debugger.chained_frames([root, *chained])
    assert [f.f_code.co_name for f in frames[:3]] == ['lookup', 'top',
                                                      'test_chained_exceptions_show_whole_stack']

    monkeypatch.setattr(request, 'thread', 1, raising=False)
    monkeypatch.setitem(swank_common.backtraces, 1, Backtrace(root, frames, None, chained))
    msg, kind, _ = debugger.debugger_condition_for_emacs()
    assert msg == ("'a'\n\n"
                   "During handling of the above exception, another exception occurred:\n\n"
                   "KeyError: 'b'\n\n"
                   "The above exception was the direct cause of the following exception:\n\n"
                   "ValueError: wrapped")
    assert kind.startswith("   [Exception of type KeyError")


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


@pytest.fixture
def show_locals(monkeypatch):
    """List the names of a frame's local variables as in sldb."""
    def show_locals(frame):
        monkeypatch.setattr(request, 'thread', 1, raising=False)
        monkeypatch.setitem(swank_common.backtraces, 1,
                            Backtrace(debugger.Paused("Step"), [frame], None, None))
        variables, _catch_tags = debugger.frame_locals_and_catch_tags(0)
        return [variable['name'] for variable in variables]

    return show_locals


def module_frame(source):
    globals = {'__name__': 'some_module'}
    exec(f"import sys\n{source}\nframes = [sys._getframe()]", globals)
    return globals['frames'][0]


def test_module_locals_are_grouped(show_locals):
    frame = module_frame("import weakref\n"
                         "def _f(): pass\n"
                         "class C: pass\n"
                         "_ = len\n"
                         "_private = 2\n"
                         "b = 3\n"
                         "a = weakref.proxy(C())  # dead")
    assert show_locals(frame) == ['b', 'a', 'frames', '_private', '_', '_f', 'C',
                                  'sys', 'weakref', '__name__', '__builtins__']


def test_function_locals_keep_their_order(show_locals):
    def f(callback, _private, x):
        return sys._getframe()

    assert show_locals(f(len, 1, 2)) == ['callback', '_private', 'x']


def test_locals_are_looked_up_as_shown(show_locals):
    frame = module_frame("def f(): pass\nx = 1\ny = 2")
    names = show_locals(frame)
    f = frame.f_locals['f']
    python_eval("new = 3; del x", frame.f_globals, frame.f_locals, save_result=False)
    assert debugger.frame_var_value(0, names.index('y')) == 2
    presentation = [Symbol(':frame-var'), 1, 0, names.index('f')]
    assert lookup_presented_object(presentation) == (f, True)
    with pytest.raises(swank_common.Abort, match="variable x is gone"):
        debugger.frame_var_value(0, names.index('x'))


def frame_of_function(n):
    return sys._getframe()


@pytest.mark.parametrize('get_frame', [
    frame_of_function,
    lambda n: sys._getframe(),
    lambda arg: next(sys._getframe() for n in [arg])], ids=['function', 'lambda', 'genexpr'])
def test_repl_in_frame(monkeypatch, get_frame):
    monkeypatch.setattr(request, 'thread', 1, raising=False)
    monkeypatch.setitem(swank_common.backtraces, 1,
                        Backtrace(debugger.Paused("Step"), [get_frame(42)], None, None))
    package = f"{debugger.frame_package_name(0)} [frame 0 in thread 1]"
    monkeypatch.setattr(request, 'module', package, raising=False)
    assert python_eval("n + 1", save_result=False) == 43


def test_assign_in_frame_without_locals():
    def no_locals():
        return sys._getframe()

    frame, globals = no_locals(), {'__name__': __name__}
    python_eval("new = 1", globals, frame.f_locals, save_result=False)
    assert 'new' not in globals
