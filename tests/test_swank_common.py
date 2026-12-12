import functools
import math
import sys
from types import ModuleType

import jedi
import pytest

from swanky_python import completions, swank_common
from swanky_python.swank_common import request, safe_signature


def test_safe_signature_handles_cached_property():
    class Example:
        @functools.cached_property
        def value(self):
            return 1

    assert safe_signature(Example.__dict__['value']) is None


def test_safe_signature_from_docstring():
    assert safe_signature(math.log) == '(x, [base=math.e])'
    assert safe_signature(getattr) == '(object, name[, default]) -> value'
    assert safe_signature(iter) == '(iterable) -> iterator\n(callable, sentinel) -> iterator'


REENTRANT_PREDEFINE_SOURCE = '''class Intervals:
    def __init__(self, intervals):
        self.intervals = intervals

    def __add__(self, n):
        pass

    def lower_bound(self, bound):
        return Intervals([(max(bound, lower), upper, count)
                          for lower, upper, count in self.intervals])

    def __or__(self, other):
        for lower, upper, count in self.intervals + other.intervals:
            pass


intervals = Intervals([(0, 1, 1)])
for line in "ab":
    intervals += 1
    intervals |= intervals.lower_bound(0)
    intervals = intervals.lower_bound(0)
'''


def test_jedi_reentrant_predefine_names():
    line = REENTRANT_PREDEFINE_SOURCE.splitlines()[12]
    defs = jedi.Script(REENTRANT_PREDEFINE_SOURCE).infer(13, line.index('count'))
    assert [d.name for d in defs] == ['int']


LIVE_SOURCE = '''\
class Thing:
    def frobnicate(self):
        pass

for name in ['alpha']:
    globals()[name] = Thing()
'''


@pytest.fixture
def live_buffer(monkeypatch, tmp_path):
    """Returns a function making the active buffer a file of LIVE_SOURCE plus
    the given code, with point at the end of `point_after` in it, or at the
    end. The file's module is loaded, from LIVE_SOURCE alone."""
    path = str(tmp_path / 'livemod.py')
    module = ModuleType('livemod')
    exec(compile(LIVE_SOURCE, path, 'exec'), vars(module))
    monkeypatch.setitem(sys.modules, 'livemod', module)
    monkeypatch.setattr(request, 'module', 'livemod', raising=False)

    def set_buffer(code, point_after=None):
        content = LIVE_SOURCE + code
        point = content.index(point_after) + len(point_after) if point_after else len(content)
        monkeypatch.setattr(swank_common, 'emacs_buffer', lambda: (point, content, path))
    return set_buffer


def completion_names():
    return [name for name, _type in completions.basic_completions(None, None)]


def test_file_completion_uses_live_globals(live_buffer):
    live_buffer('alpha.frob')
    assert completion_names() == ['frobnicate']


def test_file_completion_is_static_without_loaded_module(live_buffer):
    live_buffer('alpha.frob')
    request.module = 'not_loaded_module'
    assert completion_names() == []


def test_file_completion_retries_with_dynamic_params(live_buffer):
    code = 'def only_str(param):\n    return param.isdig\n'
    live_buffer(code, 'isdig')
    assert completion_names() == []  # no call sites to infer param from
    live_buffer(code + 'only_str("s")\n', 'isdig')
    assert completion_names() == ['isdigit']


def test_resolve_name_infers_from_live_globals(live_buffer):
    live_buffer('beta = alpha\nbeta')
    assert swank_common.resolve_name('beta') == (
        sys.modules['livemod'].Thing, 'livemod.Thing')
