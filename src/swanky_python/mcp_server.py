import asyncio
import contextlib
import io
import logging
import os
import threading
import traceback
import warnings
from pathlib import Path
from typing import Any

import uvicorn
from authlib.deprecate import AuthlibDeprecationWarning
from fastmcp import Context, FastMCP
from fastmcp.server.middleware import Middleware, MiddlewareContext
from pydantic import BaseModel, Field

from . import ai
from .swank_common import backtraces, defslimefun, python_eval, repr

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


@defslimefun
def cleanup_session(session_id: str):
    _session_globals.pop(session_id, None)


@defslimefun
def seed_autodebug_context(session_id, thread_id):
    """Seed SESSION_ID globals with debugger context for THREAD_ID."""
    frames = backtraces[thread_id].frames

    globals = _globals_for_session(session_id)
    globals['frame_locals'] = [frame.f_locals for frame in frames]
    globals['frame_source'] = lambda id: ai.frame_source(frames[id])


class ExecutionResult(BaseModel):
    result: str = Field(description="repr of the result of the last top-level "
                        "expression or assignment in code, or None if the final top-level form is a statement")
    output: str = Field(description="stdout and stderr outputted by code")
    error: bool = Field(description="whether an exception was raised when executing code")


class OpencodeContextMiddleware(Middleware):
    async def on_call_tool(self, context: MiddlewareContext, call_next):
        args = context.message.arguments

        session_id = args.pop("_opencode_session_id", None)

        if session_id is not None:
            ctx = context.fastmcp_context
            await ctx.set_state("opencode_session_id", session_id, serializable=False)

        return await call_next(context)


mcp.add_middleware(OpencodeContextMiddleware())


def python_eval_with_output(code, globals):
    output = io.StringIO()
    with contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
        result = python_eval(code, globals=globals, ai=True)
    return result, output.getvalue()


@mcp.tool
async def execute_python(code: str, ctx: Context) -> ExecutionResult:
    """Execute Python code within the persistent python process of the
    application you are helping to develop.

    _ is a python variable containing the result of the last call to execute_python

    Use this to introspect and interact with the application, lookup help(...)
    for functions, inspect the values of variables etc. Use it to run and verify
    that code you write is working correctly.

    Runtime behavior:
    - The Python process is persistent across calls.
    - When you edit application files, those code changes are automatically
      reloaded before the next execute_python call. Old references to functions
      and classes are updated to use the new code, similar to IPython's autoreload extension.
    - You do not need to restart the process or manually reload modules to test newly edited code.

    Returns:
        result: repr of the result of the last top-level expression or assignment in code,
                or None if the final top-level form is a statement
        output: stdout and stderr outputted by code
        error: true if an exception was raised while executing code, if so the traceback is in output
    """
    # the model can get confused seeing this argument and start trying to pass
    # it as part of code
    # hopefully opencode #28225 or similar is implemented, allowing us a way to
    # pass the session id in a cleaner way without the model seeing it
    if '_opencode_session_id=' in code:
        return ExecutionResult(
            result=repr(None),
            output="DO NOT try to pass in _opencode_session_id, "
            "it is added to the tool arguments automatically",
            error=True
        )
    session_id = await ctx.get_state("opencode_session_id") or ctx.session_id

    globals = _globals_for_session(session_id)
    previous_result = globals.get("_")

    try:
        result, output = await asyncio.to_thread(
            python_eval_with_output,
            code,
            globals
        )
    except Exception:
        globals["_"] = previous_result
        return ExecutionResult(
            result=repr(None),
            output=traceback.format_exc(),
            error=True,
        )

    if result is None:
        globals["_"] = previous_result

    return ExecutionResult(result=repr(result),
                           output=output,
                           error=False)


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


@defslimefun
def stop_mcp():
    if _mcp_server is not None:
        _mcp_server.should_exit = True
    else:
        logging.warn("MCP is already stopped")
