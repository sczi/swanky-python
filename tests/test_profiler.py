import sys
import sysconfig
import threading
from collections import namedtuple

import pytest
from sexpdata import loads

from swanky_python import profiler, server
from swanky_python.swank_common import Abort, request

Frame = namedtuple('Frame', 'filename location funcname')

STDLIB = sysconfig.get_paths()['stdlib']


def frame(filename, funcname='f'):
    return Frame(filename, (1, 1, 0, 1), funcname)


THREADING = frame(f"{STDLIB}/threading.py", 'Thread.run')
QUEUE = frame(f"{STDLIB}/queue.py", 'Queue.get')
SERVER = frame(f"{profiler.PKG}server.py", 'handle_msg')
EVAL = frame(f"{profiler.PKG}swank_common.py", 'python_eval')
REPL = frame("<repl source #3>", '<module>')
USER = frame("/home/someone/project/mod.py", 'work')


@pytest.mark.parametrize('stack, kept', [
    ([THREADING, SERVER, EVAL, REPL, USER, QUEUE], [REPL, USER, QUEUE]),  # REPL eval
    ([THREADING, SERVER, EVAL, USER], [USER]),  # eval of a file's region
    ([THREADING, SERVER, QUEUE, USER], [USER]),  # swank calling the user via a library
    ([THREADING, SERVER, QUEUE], []),           # swank idling
    ([THREADING, SERVER, EVAL], []),            # swank working
    ([THREADING, QUEUE], []),                   # e.g. an idle thread pool
    ([frame("<stdin>", '<module>'), THREADING], []),
    ([THREADING, USER, QUEUE], [THREADING, USER, QUEUE]),  # a user's thread
    ([THREADING, USER, EVAL, QUEUE], [THREADING, USER, EVAL, QUEUE]),  # calling swank
])
def test_keep(stack, kept):
    assert profiler.keep(stack) == kept
    assert profiler.keep(stack, include_swank=True) == stack


def test_char_column():
    text = 'x = "héllo wörld" + f(y)'
    col = len(text[:text.index('f(')].encode())
    assert col != text.index('f(')
    assert profiler.char_column(text, col) == text.index('f(')


def test_def_lines(tmp_path):
    file = tmp_path / "defs.py"
    file.write_text("class A:\n"
                    "    def meth(self):\n"
                    "        def inner():\n"
                    "            pass\n")
    lines = profiler.def_lines(str(file))
    assert (lines['A'], lines['A.meth'], lines['A.meth.<locals>.inner']) == (1, 2, 3)


HOT = '    return len("héllo wörld") + sum(range(1000))\n'
SOURCE = f'''\
import time


def hot():
{HOT}

def busy(seconds):
    end = time.time() + seconds
    while time.time() < end:
        hot()
'''

INTERVAL = 200  # µs


def profile(target, mode='cpu', seconds=0.05):
    """Profile target(seconds) running in another thread. Profiling starts
    first, so its lowered switch interval keeps a busy target from starving
    the sampler, and us."""
    profiler.start_profiling(mode, INTERVAL)
    thread = threading.Thread(target=target, args=[seconds])
    thread.start()
    thread.join()
    return profiler.stop_profiling()


@pytest.fixture
def busy_module(monkeypatch, tmp_path):
    (tmp_path / "prof_mod.py").write_text(SOURCE)
    monkeypatch.syspath_prepend(str(tmp_path))
    import prof_mod
    yield prof_mod
    del sys.modules['prof_mod']
    if profiler.running:
        profiler.stop_profiling()


@pytest.mark.parametrize('mode', ['cpu', 'wall'])
def test_profile(busy_module, mode):
    report = profile(busy_module.busy, mode)
    functions = {f['name']: f for f in report['functions']}
    assert functions['prof_mod.busy']['line'] == 8
    assert functions['prof_mod.hot']['line'] == 4

    [file] = [f for f in report['files'] if f['file'] == busy_module.__file__]
    line, _, _, text = max(file['lines'], key=lambda line: line[1])
    assert (line, text) == (5, HOT.rstrip('\n'))
    assert any(text[col:end_col] in ('sum(range(1000))', 'range(1000)')
               for start, col, end, end_col, _, _ in file['spans']
               if start == end == line)

    names = [f['name'] for f in report['functions']]
    for count, *ids in report['stacks']:
        stack = [report['functions'][id] for id in ids]
        assert not any('profiling/sampling' in f['file'] for f in stack)
        assert not stack[0]['file'].startswith(profiler.PKG)
    assert sum(count for count, *_ in report['stacks']) == report['samples'] > 0
    assert 'prof_mod.hot' in names


# Each step must outlast the switch interval for the sampler to get the GIL;
# a loop giving it up more often, in select(), starves the sampler.
ASYNC_HOT = '    return sum(range(20_000))\n'
ASYNC_SOURCE = f'''\
import asyncio
import time


async def hot():
{ASYNC_HOT}

async def busy(seconds):
    end = time.time() + seconds
    while time.time() < end:
        await hot()
        await asyncio.sleep(0)


async def idle(seconds):
    await asyncio.sleep(seconds)


async def both(seconds):
    await asyncio.gather(busy(seconds), idle(seconds))


def main(seconds):
    asyncio.run(both(seconds))
'''


@pytest.fixture
def async_module(monkeypatch, tmp_path):
    (tmp_path / "async_prof_mod.py").write_text(ASYNC_SOURCE)
    monkeypatch.syspath_prepend(str(tmp_path))
    import async_prof_mod
    yield async_prof_mod
    del sys.modules['async_prof_mod']
    if profiler.running:
        profiler.stop_profiling()


def stacks(report):
    """The report's stacks, as (count, [function name, ...]), most sampled first."""
    names = [f['name'] for f in report['functions']]
    return sorted(((count, [names[id] for id in ids]) for count, *ids in report['stacks']),
                  reverse=True)


def test_profile_async_running(async_module):
    """Sees the running task's code, though the loop yields every step."""
    report = profile(async_module.main, 'async-running')
    [(_, top), *_] = stacks(report)
    assert top[-3:] == ['Task (<task>)', 'async_prof_mod.busy', 'async_prof_mod.hot']
    [file] = [f for f in report['files'] if f['file'] == async_module.__file__]
    line, _, _, text = max(file['lines'], key=lambda line: line[1])
    assert (line, text) == (6, ASYNC_HOT.rstrip('\n'))
    assert sys.getswitchinterval() == 0.005


def test_profile_async_all(async_module):
    """Sees where tasks await, as well as the running one."""
    report = profile(async_module.main, 'async-all')
    top_two = [stack[-3:] for _, stack in stacks(report)[:2]]
    assert ['Task (<task>)', 'async_prof_mod.idle', 'asyncio.tasks.sleep'] in top_two
    assert any(stack[-2:] == ['Task (<task>)', 'async_prof_mod.busy'] for stack in top_two)


def test_async_misses_sync_code(busy_module):
    """Async modes sample only tasks, so don't see code run outside them."""
    report = profile(busy_module.busy, 'async-running')
    assert 'prof_mod.hot' not in [f['name'] for f in report['functions']]


def test_frame_key():
    def task(name):
        return Frame('<task>', None, name)
    assert profiler.frame_key(task('Task-68')) == ('<task>', 'Task')
    assert profiler.frame_key(task('Task-7 (2 parents)')) == ('<task>', 'Task (2 parents)')
    assert profiler.frame_key(task('fetcher')) == ('<task>', 'fetcher')
    assert profiler.frame_key(USER) == (USER.filename, 'work')


def profile_form(code):
    """The form slime-py-profile-next-eval-prefix sends to profile evaluating code."""
    return loads(f'''
      (cl:list (profiler:start-profiling "cpu" {INTERVAL} nil)
               (cl:unwind-protect
                   (cl:list (swank:interactive-eval "{code}") (profiler:stop-profiling))
                 (cl:and (profiler:profiling-p) (profiler:stop-profiling))))''')


@pytest.fixture
def in_main(monkeypatch):
    """Evaluate requests in __main__, as handle_msg would set up."""
    monkeypatch.setattr(request, 'module', '__main__', raising=False)


def test_profile_form(busy_module, in_main):
    start, (value, report) = server.swank_eval(profile_form("__import__('prof_mod').busy(0.05) or 42"))
    assert start.startswith('Profiling')
    assert value == '=> 42'
    assert 'prof_mod.hot' in [f['name'] for f in report['functions']]
    assert not profiler.profiling_p()


def test_profile_form_error(busy_module, in_main):
    with pytest.raises(ZeroDivisionError):
        server.swank_eval(profile_form('1/0'))
    assert not profiler.profiling_p()


def test_start_stop_errors(busy_module):
    with pytest.raises(Abort):
        profiler.stop_profiling()
    assert profiler.start_profiling('wall', 1000) == "Profiling (wall, 1000µs)…"
    assert profiler.profiling_p()
    with pytest.raises(Abort):
        profiler.start_profiling('wall', 1000)
    profiler.stop_profiling()
    assert not profiler.profiling_p()
    with pytest.raises(Abort):
        profiler.start_profiling('gil', 1000)
    assert not profiler.profiling_p()
