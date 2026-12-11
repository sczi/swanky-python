import functools
import math

import jedi

from swanky_python.swank_common import safe_signature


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
