import pickle
import sys

import pytest

from swanky_python.swank_common import python_eval

pytest.importorskip("fastmcp")

from swanky_python.mcp_server import _globals_for_session, cleanup_session  # noqa: E402


@pytest.fixture
def session():
    yield "ses_test"
    cleanup_session("ses_test")


def session_eval(session, code):
    return python_eval(code, _globals_for_session(session), save_result=False)


def test_session_keeps_its_own_globals(session):
    session_eval(session, "x = 1")
    assert session_eval(session, "x") == 1
    assert "x" not in _globals_for_session("ses_other")
    cleanup_session("ses_other")


def test_classes_defined_in_session(session):
    point = session_eval(session, """
from __future__ import annotations
from dataclasses import dataclass

@dataclass
class Point:
    x: int

Point(1)""")
    assert pickle.loads(pickle.dumps(point)) == point


def test_cleanup_session(session):
    f = session_eval(session, "x = 1\ndef f(): return x\nf")
    assert f.__module__ in sys.modules
    cleanup_session(session)
    assert f.__module__ not in sys.modules
    assert f() == 1  # e.g. a view defined in the session still works
    assert "x" not in _globals_for_session(session)
