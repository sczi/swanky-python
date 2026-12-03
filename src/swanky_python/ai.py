import inspect
import json
import linecache

from sexpdata import Symbol

from . import debugger, inspector
from .swank_common import (AIExplanation, backtraces, defslimefun,
                           get_repl_source, recent_evals, repr, request,
                           safe_signature)

ERROR_START_MARKER = "⟪ERROR_START⟫"
ERROR_END_MARKER = "⟪ERROR_END⟫"

# image types opencode can send to a model, and how many to attach to a prompt
ATTACHABLE_IMAGE_TYPES = {"png", "jpeg", "gif", "webp", "bmp"}
MAX_IMAGES = 5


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


def format_file_lines(filename, lines, first, total):
    """Format `lines` of `filename` starting at line `first` like opencode's read tool:
    a header, numbered lines, and a note on where to continue if the file goes on."""
    last = first + len(lines) - 1
    numbered = "\n".join(f"{first + i}: {line}" for i, line in enumerate(lines))
    more = (f"\n[Output truncated. Continue reading with offset: {last + 1}]"
            if last < total else "")
    return f"Read file {filename}, lines {first}-{last}\n{numbered}{more}"


def _source_span(obj):
    """Return (filename, file_lines, first, last) for the definition of `obj`."""
    filename = inspect.getfile(obj)
    if repl_source := get_repl_source(filename):
        lines = repl_source.splitlines(keepends=True)
        first = obj.__code__.co_firstlineno
        return filename, lines, first, first + len(inspect.getblock(lines[first - 1:])) - 1
    filename = inspect.getsourcefile(obj) or filename
    block, first = inspect.getsourcelines(obj)
    first = max(first, 1)
    return filename, linecache.getlines(filename), first, first + len(block) - 1


def object_source(obj, name):
    """Return the source defining `obj` formatted like opencode's read tool, or
    its repr when it has no source file."""
    obj = inspect.unwrap(obj)
    try:
        filename, lines, first, last = _source_span(obj)
    except (TypeError, OSError, AttributeError):
        sig = safe_signature(obj) if callable(obj) else None
        return f"{name} (no source file)\n{repr(obj)}" + (f"\nSignature: {sig}" if sig else "")
    return format_file_lines(filename, [line.rstrip("\r\n") for line in lines[first - 1:last]],
                             first, len(lines))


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


@defslimefun
def inspector_view_prompt(description):
    """Return prompt and context for an AI session planning an inspector view
    of the inspected object."""
    obj = inspector.inspector_state.object
    cls = type(obj)
    name = f"{cls.__module__}.{cls.__qualname__}"
    existing = ", ".join(v.name for v in inspector.object_views(obj))
    return f"""Plan a new inspector view for instances of {cls.__qualname__}: {description}

The inspected instance is stored in __inspected_object__. Use the
swanky_python_execute_python tool to investigate it in the live Python process,
and to try out the view function on it, e.g. list(view_func(__inspected_object__)).

Views are defined with the `view` decorator from swanky_python:
```text
{inspect.getdoc(inspector.view)}
```

If the class is defined in this project, define the view as a @view("Name")
method in the class body. Otherwise (builtin or third-party class) define it as a
@view(Type, "Name") function, and propose where it should live.

Views that already apply to this object: {existing}

Source of {name}:
{object_source(cls, name)}
"""


@defslimefun
def inspector_question_prompt(question):
    """Return [prompt, images] for an AI session answering a question
    about the inspected object."""
    state = inspector.inspector_state
    context, images = _object_context(state.object)
    explanation = (f"\nExplanation of the object an AI gave the developer earlier:\n{state.explanation}\n"
                   if state.explanation else "")
    return [f"""{question}

The question is about the live Python object stored in __inspected_object__. Use the
swanky_python_execute_python tool to investigate it in the live Python process.

{context}
{explanation}""", images]


def _truncate(string, limit):
    return string if len(string) <= limit else string[:limit] + "\n[truncated]"


def _default_view(obj):
    """Return (text, images) of the first applicable view of `obj`, e.g. Items for
    a dict or Raw for a plain object. images are base64 encoded, and the text
    refers to them by the names opencode gives attachments."""
    state = inspector.InspectorState(obj)
    state.prepare_content()
    text, images = "", []
    for part in state.content:
        if isinstance(part, str):
            text += part
        elif part[0] == Symbol(":value"):
            text += part[1]
        elif part[0] == Symbol(":image"):
            _, [image], description = part
            type = image["type"].value()
            if type in ATTACHABLE_IMAGE_TYPES and len(images) < MAX_IMAGES:
                images.append(image["data"])
                text += f"[attachment-{len(images)}: {description}]"
            else:
                text += f"[{type} image: {description}, not attached]"
    return text, images


def _object_context(obj):
    """Return (text, images) describing `obj` and what the developer has been doing,
    for use in a prompt."""
    cls = type(obj)
    name = f"{cls.__module__}.{cls.__qualname__}"
    has_source = inspect.isclass(obj) or inspect.isroutine(obj) or inspect.ismodule(obj)
    definition = obj if has_source else cls
    evals = "\n\n".join(_truncate(code.strip(), 1000) for code in recent_evals)
    contents, images = _default_view(obj)
    return f"""Type: {name}

repr:
{repr(obj)}

Contents shown in the inspector:
{_truncate(contents, 4000)}

Source:
{_truncate(object_source(definition, getattr(definition, "__qualname__", name)), 4000)}

Code the developer recently evaluated, oldest first:
{evals}""", images


def explanation_prompt(obj):
    """Return (prompt, images) for an LLM to explain `obj`."""
    context, images = _object_context(obj)
    return f"""Explain this live Python object to the developer inspecting it.

Say what it is and what its current state means in practice, rather than listing
its attributes. Point out anything surprising or likely to cause problems, such as
an uncommitted transaction or NaNs in an array, with specifics like how many and
where, and what to do about it. If it's clear how the object relates to what the
developer is working on, explain that too. Don't invent problems if there are none.

The object is stored in __inspected_object__. Use the swanky_python_execute_python
tool to check its actual state before making claims about it, and read the project's
source if it helps. The program is live, so only observe: don't mutate anything,
or consume iterators.

Answer with only the explanation, in one or two short paragraphs. Markdown is
rendered, so use it where it helps, such as backticks around code. Don't edit files,
propose a plan, or ask questions.

Example for a database connection:
This is an open, healthy connection to a SQLite database. There's a transaction in
progress that hasn't been committed yet: if your code exits without calling
`commit()`, its changes will be lost.

{context}
""", images


@inspector.view(object, "AI Explanation", depth=100)
def ai_explanation_view(obj):
    state = inspector.inspector_state
    if state.explanation:
        yield AIExplanation("", id(state), state.explanation)
    else:
        prompt, images = explanation_prompt(obj)
        yield AIExplanation(prompt, id(state), images=images)
