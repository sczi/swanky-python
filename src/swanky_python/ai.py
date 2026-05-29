import inspect
import json

from . import debugger
from .swank_common import (backtraces, defslimefun, get_repl_source, repr,
                           request)

ERROR_START_MARKER = "⟪ERROR_START⟫"
ERROR_END_MARKER = "⟪ERROR_END⟫"


def _insert_marker(lines, lineno, col, marker):
    line = lines[lineno]
    line = line[:col] + marker + line[col:]
    lines[lineno] = line


def frame_source(frame):
    info = inspect.getframeinfo(frame)
    if repl_source := get_repl_source(info.filename):
        lines = repl_source.splitlines(keepends=True)
        start_line = 1
    else:
        lines, start_line = inspect.getsourcelines(frame)
    positions = info.positions
    _insert_marker(lines, positions.end_lineno - start_line, positions.end_col_offset, ERROR_END_MARKER)
    _insert_marker(lines, positions.lineno - start_line, positions.col_offset, ERROR_START_MARKER)
    return f"""```python file={json.dumps(info.filename)} start_line="{info.lineno}"
{"".join(lines).rstrip()}
```
"""


def _format_locals(frame):
    return "\n".join(f"{name}: {repr(value)}"
                     for name, value
                     in frame.f_locals.items())


def _format_frames(frames):
    """Show all function calls with args in frames"""
    return "\n".join(f"{index}. {debugger.format_frame_funcall(frame)}"
                     for index, frame
                     in enumerate(frames))


@defslimefun
def autodebug_prompt():
    """Return prompt and context for an AI autodebugging session."""
    backtrace = backtraces[request.thread]
    exception_description = debugger.debugger_condition_for_emacs()
    frames = backtrace.frames
    return f"""Diagnose this Python exception. Identify the root cause and plan a fix.

Use the swanky_python_execute_python tool to investigate runtime state in the live Python process. Its globals for this session include:
- frame_locals: a list of local-variable dictionaries, one per stack frame.
- frame_source(frame_number): returns the filename and source code for that frame.

The source markers {ERROR_START_MARKER} and {ERROR_END_MARKER} surround the failing expression when Python provided exact position metadata.

Return:
- Root cause.
- Minimal fix plan.
- Minimal test case that reproduces the issue.
- Build-mode implementation order:
  1. Add the minimal failing test case first.
  2. Run the test and confirm it fails for the expected reason.
  3. Implement the minimal fix.
  4. Run the same test again and confirm it passes.

Do not implement the fix before adding and running the failing test. If you
cannot write a reproducing test first, stop and explain why before making code
changes.

Exception:
{exception_description[0]}
{exception_description[1]}

Top frame source:
{frame_source(frames[0])}

Top frame local variables:
```text locals
{_format_locals(frames[0])}
```

Stack frames with function arguments:
```text stack
{_format_frames(frames)}
```
"""
