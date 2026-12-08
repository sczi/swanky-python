import pytest
from sexpdata import Symbol, loads

from swanky_python import server
from swanky_python.swank_common import swank_environment


def ev(sexp):
    return server.swank_eval(loads(sexp))


@pytest.fixture
def log():
    """A list in the swank environment, which (cl:push x log) appends to."""
    yield swank_environment.setdefault(Symbol('log'), [])
    del swank_environment[Symbol('log')]


def test_and_short_circuits():
    assert ev('(cl:and 1 2 3)') == 3
    assert ev('(cl:and 1 0 (no:such-function))') == 0
    assert ev('(cl:and)') is True


def test_unwind_protect(log):
    assert ev('(cl:unwind-protect 1 (cl:push 2 log) (cl:push 3 log))') == 1
    assert log == [2, 3]
    with pytest.raises(NotImplementedError):
        ev('(cl:unwind-protect (no:such-function) (cl:push 4 log))')
    assert log == [2, 3, 4]
