import asyncio
import contextlib
import io
import logging
import os
import threading
import warnings
from pathlib import Path
from typing import Any

import uvicorn
from authlib.deprecate import AuthlibDeprecationWarning
from fastmcp import Context, FastMCP
from pydantic import BaseModel, Field

from .swank_common import python_eval, repr

# needed to filter deprecation warning inside fastmcp jwt.py
with warnings.catch_warnings():
    warnings.filterwarnings("ignore", category=AuthlibDeprecationWarning)
    from fastmcp.server.auth.providers.jwt import StaticTokenVerifier


TOKEN = Path('~/.slime-secret').expanduser().read_text().strip()
PORT = os.environ.get('SWANKY_PYTHON_MCP_PORT', 8000)
_mcp_server = None

auth = StaticTokenVerifier(
    tokens={
        TOKEN: {
            "client_id": "local-client",
        }
    }
)

mcp = FastMCP(name="swanky_python", auth=auth)

_session_globals: dict[str, dict[str, Any]] = {}


def _globals_for_session(session_id: str) -> dict[str, Any]:
    return _session_globals.setdefault(session_id, {"__name__": f"__mcp_{session_id}__"})


class ExecutionResult(BaseModel):
    result: str = Field(description="repr of the result of the last expression in code")
    output: str = Field(description="stdout and stderr outputted by code")


@mcp.tool
def execute_python(code: str, ctx: Context) -> ExecutionResult:
    """Execute Python code within the persistent python process of the
    application you are helping to develop.

    _ is a python variable containing the result of the last call to execute_python

    Use this to introspect and interact with the application, lookup help(...)
    for functions, inspect the values of variables etc. Use it to run and verify
    that code you write is working correctly.

    Returns:
        result: repr of the result of the last expression in code
        output: stdout and stderr outputted by code
    """

    output = io.StringIO()
    session_id = ctx.session_id

    globals = _globals_for_session(session_id)
    previous_result = globals.get("_")

    with contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
        result = python_eval(code, globals=globals, ai=True)

    if result is None:
        globals["_"] = previous_result

    return ExecutionResult(result=repr(result),
                           output=output.getvalue())


def _run_mcp():
    global _mcp_server
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)

    app = mcp.http_app()

    config = uvicorn.Config(
        app,
        host='127.0.0.1',
        port=PORT,
        log_level="warning"
    )
    _mcp_server = uvicorn.Server(config)

    try:
        asyncio.run(_mcp_server.serve())
    except asyncio.CancelledError:
        pass
    finally:
        _mcp_server = None
        loop.close()


def start_mcp():
    if _mcp_server:
        logging.warn("MCP Server already started")
        return

    threading.Thread(target=_run_mcp,
                     name="Swanky MCP",
                     daemon=True).start()


def stop_mcp():
    if _mcp_server is not None:
        _mcp_server.should_exit = True
    else:
        logging.warn("MCP is already stopped")
