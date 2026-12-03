import random
import sys
from functools import cached_property, partial
from types import ModuleType

import pytest
from swanky_python.autoimport import get_candidates


def test_autoimport():
    assert next(get_candidates('reduce'))[0] == 'functools'


@pytest.mark.parametrize('obj', [partial(int, base=2), cached_property(len),  # no __qualname__
                                 str.upper, (x for x in [])])  # no __module__
def test_autoimport_unusual_objects(monkeypatch, obj):
    module = ModuleType('some_module')
    module.some_object = obj
    monkeypatch.setitem(sys.modules, 'some_module', module)
    assert [candidate[0] for candidate in get_candidates('some_object')] == ['some_module']


def test_autoimport_function_without_module():
    assert random.random.__module__ is None
    assert 'random' in [candidate[0] for candidate in get_candidates('random')]
