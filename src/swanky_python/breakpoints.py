"""Breakpoints on lines of source, which open sldb when reached."""
import ast
import inspect
import linecache
import os
import sys
import traceback
from contextlib import contextmanager
from dataclasses import dataclass
from functools import lru_cache
from sys import monitoring

from . import debugger
from .swank_common import (Abort, cache_source, code_objects, compile_source,
                           defslimefun, emacs_location, find_source, lines_moved,
                           resolve_name, source_lines)

TOOL = 4
TOOL_NAME = "swank breakpoints"
STARTS = monitoring.events.PY_START | monitoring.events.PY_RESUME


@dataclass
class Breakpoint:
    """On a `line` of the current source, which may differ from that of running code."""
    filename: str
    line: int
    function: str | None = None  # if it was set by name
    enabled: bool = True

    @property
    def name(self):
        return self.function or f"{self.filename}:{self.line}"

    @property
    def place(self):
        return real_filename(self.filename), self.line


breakpoints: list[Breakpoint] = []

# real filename -> (current source lines, line numbers with an enabled breakpoint)
active: dict[str, tuple[list[str], set[int]]] = {}


@lru_cache(maxsize=None)
def real_filename(filename):
    return filename if filename.startswith('<') else os.path.realpath(filename)


def current_source(filename):
    try:
        return source_lines(filename)
    except OSError:  # e.g. the file was deleted
        return []


# Monitoring

@lru_cache(maxsize=None)
def break_lines(_filename, code):
    """Lines of `code`, as numbered when it was compiled, that have a breakpoint.
    The filename is for the cache, as equal code can come from different files."""
    source, lines = active.get(real_filename(code.co_filename), ([], ()))
    if not lines:
        return set()
    moved = lines_moved(code, source)
    return {line - moved for line in lines} & {line for _, _, line in code.co_lines()}


def on_start(code, _offset=None):
    if break_lines(code.co_filename, code):
        monitoring.set_local_events(TOOL, code, monitoring.events.LINE)
    return monitoring.DISABLE  # until the breakpoints change


def on_line(code, line):
    if line not in break_lines(code.co_filename, code):
        return monitoring.DISABLE
    debugger.pause_at(sys._getframe(1))


def update():
    """Monitor the code that has enabled breakpoints, after a change to them."""
    global active
    new = {}
    for b in breakpoints:
        if b.enabled:
            filename, line = b.place
            new.setdefault(filename, (current_source(b.filename), set()))[1].add(line)
    active = new
    break_lines.cache_clear()
    if not active:
        return stop()

    if monitoring.get_tool(TOOL) != TOOL_NAME:
        monitoring.use_tool_id(TOOL, TOOL_NAME)
    monitoring.register_callback(TOOL, monitoring.events.PY_START, on_start)
    monitoring.register_callback(TOOL, monitoring.events.PY_RESUME, on_start)
    monitoring.register_callback(TOOL, monitoring.events.LINE, on_line)
    monitoring.set_events(TOOL, STARTS)
    for frame in sys._current_frames().values():  # these have already started
        for f, _ in traceback.walk_stack(frame):
            on_start(f.f_code)
    monitoring.restart_events()


def stop():
    """Stop monitoring. Keeps the tool id, as callbacks may be running in other threads."""
    global active
    active = {}
    break_lines.cache_clear()
    if monitoring.get_tool(TOOL) == TOOL_NAME:
        monitoring.set_events(TOOL, monitoring.events.NO_EVENTS)


@contextmanager
def monitored():
    """Have breakpoints in effect while connected to Emacs."""
    update()
    try:
        yield
    finally:
        stop()


# Setting breakpoints

def function_definitions(source):
    return [node for node in ast.walk(ast.parse(source))
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))]


def reachable_line(filename, line):
    """First line from `line` on that has code. For a def, that is in its body."""
    source = ''.join(current_source(filename))
    try:
        module = compile_source(source)
    except (SyntaxError, ValueError) as e:
        raise Abort(f"can't set a breakpoint, {e}")
    with_code = {n for code in code_objects(module) if code.co_name != '__annotate__'
                 for _, _, n in code.co_lines() if n}
    bodies = {d.lineno: d.body[0].lineno for d in function_definitions(source)}

    def following(line):
        if later := [n for n in with_code if n >= line]:
            return min(later)
        raise Abort("no code to break on here or below")

    line = following(line)
    return following(bodies.get(line, line))


def add(breakpoint):
    """Add `breakpoint`, instead of any other with its place or name."""
    breakpoints[:] = [b for b in breakpoints
                      if b.place != breakpoint.place and b.name != breakpoint.name]
    breakpoints.append(breakpoint)
    update()


def find(name):
    """The breakpoint called `name`, which for a function needn't be its full name."""
    def named(name):
        return next((b for b in breakpoints if b.name == name), None)
    return named(name) or (breakpoints and named(resolve_name(name)[1])) or None


def set_enabled(breakpoints, enabled):
    for b in breakpoints:
        b.enabled = enabled
    update()


def toggle_line(filename, line):
    """Toggle the breakpoint at `line`, or else the first line after it with code.
    Returns a message, also on failure, as SLIME doesn't show why a request aborted."""
    places = {b.place for b in breakpoints}
    if (real_filename(filename), line) not in places:
        try:
            line = reachable_line(filename, line)
        except Abort as a:
            return a.msg
    new = Breakpoint(filename, line)
    if new.place in places:
        breakpoints[:] = [b for b in breakpoints if b.place != new.place]
        update()
        return f"Breakpoint removed from line {line}"
    add(new)
    return f"Breakpoint set on line {line}"


@defslimefun
def toggle_line_and_list(filename, line):
    """In one reply, as Emacs had better not wait for more once a breakpoint can be hit."""
    return [toggle_line(filename, line), list(list_of_breakpoints())]


@defslimefun
def sync_lines(filename, moves, text=None):
    """Follow edits in Emacs: `moves` has the [old, new] line of each breakpoint in
    `filename`, and `text` is its source if there are unsaved changes."""
    if text:
        cache_source(filename, text)
    else:
        linecache.cache.pop(filename, None)
    moved = dict(moves or [])
    for b in breakpoints:
        if real_filename(b.filename) == real_filename(filename):
            b.line = moved.get(b.line, b.line)
    breakpoints[:] = {b.place: b for b in breakpoints}.values()  # some may have met
    update()


@defslimefun('slime-breakpoints')
def list_of_breakpoints():
    for b in breakpoints:
        try:
            location = emacs_location(b.filename, b.line)
        except OSError:
            location = None
        yield {'name': b.name, 'file': b.filename, 'line': b.line,
               'enabled': b.enabled, 'location': location}


# The commands of slime-breakpoints, which take the name of a function

@defslimefun
def find_breakpoint(_function_name):
    """SLIME uses this to find definitions hidden by a breakpoint wrapper, but ours hide none."""
    return None


def entered_function(obj):
    """The python function that calling `obj` enters, or None."""
    if inspect.isclass(obj):
        obj = obj.__init__
    elif not inspect.isroutine(obj) and not hasattr(obj, '__wrapped__'):
        obj = getattr(obj, '__call__', None)
    function = inspect.unwrap(getattr(obj, '__func__', obj))
    return function if inspect.isfunction(function) else None


@defslimefun
def break_on_entry(name):
    obj, full_name = resolve_name(name)
    function = entered_function(obj)
    if function is None:
        raise Abort(f"no python function to break on: {name}")
    try:
        filename, _, first, _ = find_source(function)
    except OSError as e:
        raise Abort(str(e))
    # the source starts at any decorators, so find the def, if it's not a lambda
    line = min((d.lineno for d in function_definitions(''.join(current_source(filename)))
                if d.name == function.__name__ and d.lineno >= first), default=first)
    add(Breakpoint(filename, reachable_line(filename, line), full_name))
    return full_name


@defslimefun
def step_on_entry(name):
    """The same, as one can step from any breakpoint."""
    return break_on_entry(name)


@defslimefun
def breakpoint_installed_p(name):
    b = find(name)
    return bool(b and b.enabled)


@defslimefun
def toggle_breakpoint(name):
    if breakpoint_installed_p(name):
        return remove_breakpoint(name)
    return break_on_entry(name)


@defslimefun
def break_on_entry_and_list(name, toggle=False):
    """Like `toggle_line_and_list`, for a function. The message has its full name, as
    `resolve_name` may have found the one at point in Emacs instead of `name`."""
    try:
        if toggle and (b := find(name)) and b.enabled:
            remove_breakpoint(b.name)
            message = f"Breakpoint removed from {b.name}"
        else:
            message = f"Breakpoint set on {break_on_entry(name)}"
    except Abort as a:
        message = a.msg
    return [message, list(list_of_breakpoints())]


@defslimefun
def remove_breakpoint(name):
    if b := find(name):
        breakpoints.remove(b)
        update()


@defslimefun
def disable_breakpoint(name):
    if b := find(name):
        set_enabled([b], False)


@defslimefun
def reinstall_breakpoint(name):
    if b := find(name):
        set_enabled([b], True)


@defslimefun
def remove_all_breakpoints():
    breakpoints.clear()
    update()


@defslimefun
def disable_all_breakpoints():
    set_enabled(breakpoints, False)


@defslimefun
def reinstall_all_breakpoints():
    set_enabled(breakpoints, True)


@defslimefun
def reinstall_and_list(name=None):
    """Like `toggle_line_and_list`, to reinstall the breakpoint called `name`, or all."""
    if name:
        reinstall_breakpoint(name)
        message = "Breakpoint reinstalled"
    else:
        reinstall_all_breakpoints()
        message = "All breakpoints reinstalled"
    return [message, list(list_of_breakpoints())]
