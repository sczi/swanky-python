import inspect
import sys

exception = None
level = 1
initial_frame_count = 20
is_stepping = False
frames = []
pending_continuations = []


def debugger_info_for_emacs(start, end):
    return [debugger_condition_for_emacs(),
            format_restarts_for_emacs(),
            backtrace(start, end),
            pending_continuations]


def debugger_condition_for_emacs():
    type, value, _ = sys.exc_info()
    return [str(value), f"   [Exception of type {type.__name__}]", None]


def format_restarts_for_emacs():
    return [["abort", "Exit debugger, returning to top level."]]


def format_frame_funcall(frame):
    """Returns a string of the function call for frame with arg values."""
    func_name = inspect.getframeinfo(frame).function

    args, varargs, keywords, locals = inspect.getargvalues(frame)
    arglist = [f"{arg} = {locals[arg]}" for arg in args]
    if varargs:
        arglist.append(f"*{varargs} = {locals[varargs]}")
    if keywords:
        arglist.append(f"**{keywords} = {locals[keywords]}")

    return f"{func_name}({', '.join(arglist)})"


def backtrace(start, end):
    for frame_no, frame in enumerate(frames[start:end], start=start):
        yield [frame_no, format_frame_funcall(frame), {'restartable': True}]


def frame_locals(id):
    for key, value in frames[id].f_locals.items():
        yield {'name': key,
               'id': 0,
               'value': repr(value)}
