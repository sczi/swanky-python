import asyncio
import pickle
import sys
from concurrent.futures import ThreadPoolExecutor

import pytest

from swanky_python.swank_common import python_eval

fastmcp = pytest.importorskip("fastmcp")

from swanky_python import mcp_server  # noqa: E402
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


def test_execute_python_sets_request(session, monkeypatch):
    monkeypatch.setattr(mcp_server, "_session_id", lambda ctx: session)
    code = """
from swanky_python.rpc import y_or_n_p
from swanky_python.swank_common import pydict, type_name

class Point: pass

pydict()[0] is globals(), type_name(Point()), y_or_n_p("?")"""
    with ThreadPoolExecutor() as pool:  # request is thread local, and set in the main thread
        result = pool.submit(mcp_server.execute_python, code, None).result()
    assert result.structured_content["error"] == ""
    assert _globals_for_session(session)["_"] == (True, "Point", True)


def test_execute_python_gets_session_from_client(session):
    async def call():
        async with fastmcp.Client(mcp_server.mcp) as client:
            return await client.call_tool("execute_python", {"code": "x = 1 + 1"},
                                          meta={"ai.opencode/sessionID": session})
    result = asyncio.run(call())
    assert result.structured_content == {"result": "2", "output": "", "error": ""}
    assert _globals_for_session(session)["x"] == 2
