import functools
import math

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
