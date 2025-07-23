import inspect
import sys
import threading
import traceback
from collections import namedtuple
from itertools import takewhile

from more_itertools.recipes import nth
from sexpdata import Symbol

from . import server, swank_common
from .swank_common import Backtrace, backtraces, defslimefun

initial_frame_count = 20


def debugger_info_for_emacs(start, end):
    return [debugger_condition_for_emacs(),
            format_restarts_for_emacs(),
            backtrace(start, end),
            [swank_common.id]]


def debugger_condition_for_emacs():
    exception = backtraces[swank_common.thread].exception
    if isinstance(exception, SyntaxError):
        msg = f'''  File "{exception.filename}", line {exception.lineno}
    {exception.text}{" " * (3 + exception.offset)}^
{exception.msg}'''
    else:
        msg = str(exception)

    return [msg, f"   [Exception of type {type(exception).__name__}"
            f" in thread {threading.current_thread().name}]", None]


def format_restarts_for_emacs():
    return [["abort", "Exit debugger, returning to top level."]]


def safe_str(obj):
    try:
        return str(obj)
    except Exception:
        return swank_common.repr(obj)


def format_frame_funcall(frame):
    """Returns a string of the function call for frame with arg values."""
    func_name = inspect.getframeinfo(frame).function

    args, varargs, keywords, locals = inspect.getargvalues(frame)
    arglist = [f"{arg} = {repr(locals[arg])}" for arg in args]
    if varargs:
        arglist.append(f"*{varargs} = {repr(locals[varargs])}")
    if keywords:
        arglist.append(f"**{keywords} = {repr(locals[keywords])}")

    return f"{func_name}({', '.join(arglist)})"


def backtrace(start, end):
    for frame_no, frame in enumerate(backtraces[swank_common.thread].frames[start:end], start=start):
        yield [frame_no, format_frame_funcall(frame), {'restartable': True}]


def frame_locals(id):
    for key, value in backtraces[swank_common.thread].frames[id].f_locals.items():
        yield {'name': key,
               'id': 0,
               'value': swank_common.repr(value)}


@defslimefun('swank/backend')
def frame_var_value(frame_id, var_id):
    return nth(backtraces[swank_common.thread].frames[frame_id].f_locals.values(), var_id)


def start_debugger(exception, native_id, frames):
    # filter swank frames from backtrace
    frames = list(takewhile(lambda frame:
                            frame.f_globals['__name__'] != 'swanky_python.swank_common',
                            frames))
    swank_common.thread = native_id
    backtraces[swank_common.thread] = Backtrace(exception, frames, swank_common.id)

    swank_common.swank_send([Symbol(':debug'), swank_common.thread, 1,
                             *debugger_info_for_emacs(0, initial_frame_count)])
    swank_common.swank_send([Symbol(':debug-activate'), swank_common.thread, 1, None])


def excepthook(args):
    if args.exc_type == SystemExit:
        return

    start_debugger(args.exc_value, args.thread.native_id,
                   reversed([frame for frame, _lineno in traceback.walk_tb(args.exc_traceback)]))

    if args.thread.name == 'Swank':
        server.spawn_swank_thread()


threading.excepthook = excepthook

Args = namedtuple('Args', ['exc_type', 'exc_value', 'exc_traceback', 'thread'])
sys.excepthook = lambda type, value, traceback: excepthook(Args(type, value, traceback, threading.current_thread()))
