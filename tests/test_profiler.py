import sys
import sysconfig
import threading
from collections import namedtuple

import pytest

from swanky_python import profiler
from swanky_python.swank_common import Abort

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


@pytest.fixture
def busy_module(monkeypatch, tmp_path):
    (tmp_path / "prof_mod.py").write_text(SOURCE)
    monkeypatch.syspath_prepend(str(tmp_path))
    import prof_mod
    yield prof_mod
    del sys.modules['prof_mod']
    if profiler.running:
        profiler.stop_profiling()


def profile(module, mode='cpu'):
    profiler.start_profiling(mode, 1000)
    thread = threading.Thread(target=module.busy, args=[0.5])
    thread.start()
    thread.join()
    return profiler.stop_profiling()


@pytest.mark.parametrize('mode', ['cpu', 'wall'])
def test_profile(busy_module, mode):
    report = profile(busy_module, mode)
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
