import sys
import threading
import time
from types import ModuleType

import jedi
import pytest
import sexpdata
from sexpdata import Symbol

from swanky_python import breakpoints, debugger, swank_common
from swanky_python.server import swank_eval
from swanky_python.swank import eval_region, load_file
from swanky_python.swank_common import request

SOURCE = '''\
def double(n):
    y = n * 2
    return y


# a comment
def f():
    a = 1
    b = double(a)
    return b


def gen():
    yield 1
    yield 2


def loop(state):
    while state['go']:
        state['n'] = 1
'''


@pytest.fixture
def module(monkeypatch, tmp_path):
    file = tmp_path / "broken_mod.py"
    file.write_text(SOURCE)
    module = ModuleType(file.stem)
    module.__file__ = str(file)
    monkeypatch.setitem(sys.modules, module.__name__, module)
    monkeypatch.setattr(request, 'module', module.__name__, raising=False)
    load_file(str(file))
    yield module
    breakpoints.remove_all_breakpoints()
    assert sys.monitoring.get_events(breakpoints.TOOL) == 0
    assert debugger.Stepper.current is None


@pytest.fixture
def run(monkeypatch):
    """Call a function, answering pauses with `commands`, then continuing.
    Returns the reason and line of each pause."""
    def run(func, *commands):
        pauses, answers = [], iter(commands)

        def wait_in_sldb(frame, reason):
            pauses.append((reason, frame.f_lineno))
            return next(answers, 'continue'), frame

        monkeypatch.setattr(debugger, 'wait_in_sldb', wait_in_sldb)
        func()
        return pauses
    return run


def rpc(form):
    return swank_eval(sexpdata.loads(form))


def lines():
    return [b.line for b in breakpoints.breakpoints]


def test_toggle(module, run):
    assert breakpoints.toggle_line(module.__file__, 8) == "Breakpoint set on line 8"
    assert run(module.f) == run(module.f) == [("Breakpoint", 8)]
    assert breakpoints.toggle_line(module.__file__, 8) == "Breakpoint removed from line 8"
    assert run(module.f) == []
    breakpoints.toggle_line(module.__file__, 8)
    assert run(module.f) == [("Breakpoint", 8)]


@pytest.mark.parametrize('line, reachable', [(1, 2), (4, 8), (6, 8), (7, 8), (9, 9)])
def test_reachable_line(module, line, reachable):
    breakpoints.toggle_line(module.__file__, line)
    assert lines() == [reachable]
    breakpoints.toggle_line(module.__file__, line)
    assert lines() == []


def test_toggle_rpc(module):
    message, [listed] = rpc("(breakpoints:toggle-line-and-list "
                            f"{sexpdata.dumps(module.__file__)} 8)")
    assert (message, listed['line']) == ("Breakpoint set on line 8", 8)


def test_toggle_failure_is_a_message(module):
    assert "no code" in breakpoints.toggle_line(module.__file__, 99)
    breakpoints.sync_lines(module.__file__, None, "def f(:\n")
    assert "can't set" in breakpoints.toggle_line(module.__file__, 1)
    assert lines() == []


@pytest.mark.parametrize('command', ['next', 'step', 'continue'])
def test_pauses_once_per_line(module, run, command):
    for line in 8, 9:
        breakpoints.toggle_line(module.__file__, line)
    pauses = run(module.f, command, 'continue')
    assert pauses == [("Breakpoint", 8), ("Breakpoint", 9)]


def test_breakpoint_in_call_stepped_over(module, run):
    for line in 2, 9:
        breakpoints.toggle_line(module.__file__, line)
    assert run(module.f, 'next', 'next') == [("Breakpoint", 9), ("Breakpoint", 2), ("Step", 3)]


def test_abort(module, run):
    breakpoints.toggle_line(module.__file__, 8)
    with pytest.raises(SystemExit):
        run(module.f, 'abort')


def test_in_thread(module, run):
    def in_thread():
        thread = threading.Thread(target=module.f)
        thread.start()
        thread.join()

    breakpoints.toggle_line(module.__file__, 8)
    assert run(in_thread) == [("Breakpoint", 8)]


def test_suspended_generator(module, run):
    gen = module.gen()
    next(gen)
    breakpoints.toggle_line(module.__file__, 15)
    assert run(lambda: next(gen)) == [("Breakpoint", 15)]


def test_running_loop(module, run):
    state = {'go': True}

    def stop_at_breakpoint():
        thread = threading.Thread(target=module.loop, args=[state])
        thread.start()
        while 'n' not in state:
            time.sleep(0.001)
        breakpoints.toggle_line(module.__file__, 20)
        time.sleep(0.05)
        state['go'] = False
        thread.join()

    assert ("Breakpoint", 20) in run(stop_at_breakpoint)


def test_disable_and_reinstall(module, run):
    breakpoints.toggle_line(module.__file__, 8)
    name = f"{module.__file__}:8"
    rpc(f"(breakpoints:disable-breakpoint (cl:read-from-string '\"{name}\"))")
    assert run(module.f) == []
    [listed] = rpc("(slime-breakpoints:list-of-breakpoints)")
    assert (listed['name'], listed['line'], listed['enabled']) == (name, 8, False)
    assert listed['location'][:2] == [Symbol(':location'), {'file': module.__file__}]
    rpc(f"(breakpoints:reinstall-breakpoint (cl:read-from-string '\"{name}\"))")
    assert run(module.f) == [("Breakpoint", 8)]
    rpc("(breakpoints:disable-all-breakpoints)")
    assert run(module.f) == []
    rpc("(breakpoints:reinstall-all-breakpoints)")
    assert run(module.f) == [("Breakpoint", 8)]


def test_reinstall_and_list(module):
    for line in 8, 9:
        breakpoints.toggle_line(module.__file__, line)
    breakpoints.disable_all_breakpoints()
    message, listed = rpc(f'(breakpoints:reinstall-and-list "{module.__file__}:8")')
    assert message == "Breakpoint reinstalled"
    assert [b['enabled'] for b in listed] == [True, False]
    message, listed = rpc("(breakpoints:reinstall-and-list)")
    assert message == "All breakpoints reinstalled"
    assert [b['enabled'] for b in listed] == [True, True]


def test_function_breakpoint(module, run):
    toggle = "(breakpoints:toggle-breakpoint (cl:read-from-string '\"f\"))"
    installed = "(breakpoints:breakpoint-installed-p (cl:read-from-string '\"f\"))"
    rpc(toggle)
    assert rpc(installed)
    assert [b.name for b in breakpoints.breakpoints] == ["broken_mod.f"]
    assert run(module.f) == [("Breakpoint", 8)]
    rpc(toggle)
    assert not rpc(installed)
    assert run(module.f) == []


CALLABLES = '''\
class Plain:
    pass


class Callable:
    def __init__(self):
        self.n = 1

    def __call__(self):
        return self.n

    def method(self):
        return self.n


plain = Plain()
instance = Callable()
'''


@pytest.fixture
def callables(module):
    with open(module.__file__, 'w') as f:
        f.write(CALLABLES)
    load_file(module.__file__)
    return module


@pytest.mark.parametrize('name, line', [('Callable', 7), ('instance', 10),
                                        ('Callable.method', 13), ('instance.method', 13)])
def test_break_on_entry(callables, run, name, line):
    def call_all():
        callables.Callable()
        callables.instance()
        callables.instance.method()

    toggle = f'(breakpoints:break-on-entry-and-list "{name}" t)'
    message, [listed] = rpc(toggle)
    full_name = f"broken_mod.{name}"
    assert (message, listed['name']) == (f"Breakpoint set on {full_name}", full_name)
    assert run(call_all) == [("Breakpoint", line)]
    assert rpc(toggle) == [f"Breakpoint removed from {full_name}", []]
    assert run(call_all) == []


def test_message_names_function_found_at_point(module, monkeypatch):
    monkeypatch.setattr(swank_common, 'get_jedi',
                        lambda: (jedi.Script(SOURCE, path=module.__file__), [9, 8]))  # double(a)
    toggle = '(breakpoints:break-on-entry-and-list "typo" t)'
    assert rpc(toggle)[0] == "Breakpoint set on broken_mod.double"
    assert rpc(toggle) == ["Breakpoint removed from broken_mod.double", []]


@pytest.mark.parametrize('name', ['print', 'plain', 'Plain'])
def test_break_on_entry_failure_is_a_message(callables, name):
    assert rpc(f'(breakpoints:break-on-entry-and-list "{name}")') == [
        f"no python function to break on: {name}", []]


def test_only_source_moved(module, run):
    """Code below an edit keeps its old line numbers until it's evaluated."""
    breakpoints.toggle_line(module.__file__, 8)
    edited = "import os\n\n" + SOURCE
    rpc(f"(breakpoints:sync-lines {sexpdata.dumps(module.__file__)} '((8 10))"
        f" {sexpdata.dumps(edited)})")
    assert lines() == [10]
    assert run(module.f) == [("Breakpoint", 8)]
    with open(module.__file__, 'w') as f:
        f.write(edited)
    rpc(f"(breakpoints:sync-lines {sexpdata.dumps(module.__file__)} '((10 10)) nil)")
    load_file(module.__file__)
    assert run(module.f) == [("Breakpoint", 10)]


def test_eval_edited_function(module, run):
    breakpoints.toggle_line(module.__file__, 9)
    edited = SOURCE.replace("    a = 1\n", "    a = 0\n    a += 1\n")
    breakpoints.sync_lines(module.__file__, [[9, 10]], edited)
    function = edited[edited.index("def f"):edited.index("def gen")]
    eval_region(function, module.__file__, 7, None, edited)
    assert run(module.f) == [("Breakpoint", 10)]
