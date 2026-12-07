import asyncio
import logging
import os
import sys
import threading
import traceback
from pathlib import Path
from types import ModuleType
from typing import Any

import uvicorn
from fastmcp import Context, FastMCP
from fastmcp.exceptions import ToolError
from fastmcp.server.auth.providers.jwt import StaticTokenVerifier
from fastmcp.tools import ToolResult
from pydantic import BaseModel, Field

from . import ai, inspector
from .swank_common import (backtraces, defslimefun, python_eval, repr,
                           request, resolve_object_path)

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


def _session_module_name(session_id: str) -> str:
    return f"__mcp_{session_id}__"


def _globals_for_session(session_id: str) -> dict[str, Any]:
    """The globals of the session's module, which is in sys.modules as dataclasses,
    pickle and typing look up the module of a class there."""
    name = _session_module_name(session_id)
    return vars(sys.modules.setdefault(name, ModuleType(name)))


@defslimefun
def cleanup_session(session_id: str):
    sys.modules.pop(_session_module_name(session_id), None)


@defslimefun
def seed_autodebug_context(session_id, thread_id):
    """Seed `session_id` globals with debugger context for `thread_id`."""
    frames = backtraces[thread_id].frames

    globals = _globals_for_session(session_id)
    globals['frame_locals'] = [frame.f_locals for frame in frames]
    globals['frame_source'] = lambda id: ai.frame_source(frames[id])


@defslimefun
def seed_inspector_context(session_id):
    """Seed `session_id` globals with the inspected object."""
    _globals_for_session(session_id)['__inspected_object__'] = inspector.inspector_state.object


def _session_id(ctx: Context) -> str | None:
    try:
        return ctx.request_context.meta["ai.opencode/sessionID"]
    except (AttributeError, KeyError, TypeError):
        return None


def resolve(name: str, globals: dict[str, Any] | None = None):
    """Resolve `name` as a dotted path (or builtin), else as an expression in `globals`."""
    for full_name in (name, "builtins." + name):
        obj, _ = resolve_object_path(full_name)
        if obj is not None:
            return obj
    if globals is None:
        raise ToolError(f"Could not resolve {name!r} as a dotted name")
    try:
        return eval(name, globals)
    except Exception as e:
        raise ToolError(f"Could not resolve {name!r}: {type(e).__name__}: {e}")


class ExecutionResult(BaseModel):
    result: str = Field(description="repr of the result of the last top-level "
                        "expression or assignment in code, or None if the final top-level form is a statement")
    output: str = Field(description="stdout and stderr outputted by code")
    error: str = Field(description="traceback if an exception was raised, else empty")


def _execution_result(result="None", output="", error="") -> ToolResult:
    if error:
        text = f"Error:\n{error}"
    else:
        text = result
        if output:
            text += f"\n\nOutput:\n{output}"
    return ToolResult(content=text,
                      structured_content=ExecutionResult(result=result, output=output, error=error))


@mcp.tool(output_schema=ExecutionResult.model_json_schema())
def execute_python(code: str, ctx: Context) -> ToolResult:
    """Execute Python code within the persistent python process of the
    application you are helping to develop.

    _ is a python variable containing the result of the last call to execute_python

    Use this to introspect and interact with the application, lookup help(...)
    for functions, inspect the values of variables etc. Use it to run and verify
    that code you write is working correctly.

    Runtime behavior:
    - The Python process is persistent across calls.
    - When you edit application files, the changed code is immediately reloaded.
      Old references to functions and classes are updated to use the new code,
      similar to IPython's autoreload extension.
    - You do not normally need to restart the process or manually reload modules
      to test newly edited code. You should make edits in order, ie first adding
      an import statement before adding code that uses that new import. If you
      edit out of order the edit will still apply, but it will get an error
      while reloading the edit, which you will see. If you see an error
      reloading after an edit, then you are responsible for manually reloading
      code.

    Returns:
        result: repr of the result of the last top-level expression or assignment in code,
                or None if the final top-level form is a statement
        output: stdout and stderr outputted by code
        error: traceback if an exception was raised while executing code, else empty
    """
    if not (session_id := _session_id(ctx)):
        return _execution_result(error="This MCP only works with OpenCode v2")

    request.module = _session_module_name(session_id)
    request.is_ai_request = True
    globals = _globals_for_session(session_id)

    try:
        output, result = python_eval(code, globals,
                                     save_result=False, capture_output=True)
    except Exception:
        return _execution_result(error=traceback.format_exc())

    if result is not None:
        globals["_"] = result

    return _execution_result(repr(result), output)


@mcp.tool
def get_source(name: str, ctx: Context) -> str:
    """Return the source code defining a Python function, class, method or module.

    `name` is a dotted path such as "package.module.Class.method" or a builtin
    such as "len". If it doesn't resolve as a dotted path, it is evaluated as
    an expression in the execute_python session's globals, so "_" or
    "frame_locals[0]['self'].method" also work.

    The source is formatted like the read tool: its file path, then each line
    prefixed by its line number. Objects with no source file, e.g. builtins
    implemented in C, return their repr and signature instead.
    """
    session_id = _session_id(ctx)
    globals = _globals_for_session(session_id) if session_id else None
    return ai.object_source(resolve(name, globals), name)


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
