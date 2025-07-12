import inspect
import sys
import threading
import traceback
from collections import namedtuple
from dataclasses import dataclass
from itertools import takewhile
from types import FrameType

from sexpdata import Symbol

from . import server, swank_common

initial_frame_count = 20


@dataclass
class Backtrace:
    exception: Exception
    frames: list[FrameType]
    id: int


# mapping of thread id to backtrace info
backtraces: dict[int, Backtrace] = {}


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
    arglist = [f"{arg} = {safe_str(locals[arg])}" for arg in args]
    if varargs:
        arglist.append(f"*{varargs} = {safe_str(locals[varargs])}")
    if keywords:
        arglist.append(f"**{keywords} = {safe_str(locals[keywords])}")

    return f"{func_name}({', '.join(arglist)})"


def backtrace(start, end):
    for frame_no, frame in enumerate(backtraces[swank_common.thread].frames[start:end], start=start):
        yield [frame_no, format_frame_funcall(frame), {'restartable': True}]


def frame_locals(id):
    for key, value in backtraces[swank_common.thread].frames[id].f_locals.items():
        yield {'name': key,
               'id': 0,
               'value': swank_common.repr(value)}


def start_debugger(exception, native_id, frame_walk):
    frames = [frame for frame, _lineno in frame_walk]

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
                   reversed(list(traceback.walk_tb(args.exc_traceback))))

    if args.thread.name == 'Swank':
        server.spawn_swank_thread()


threading.excepthook = excepthook

Args = namedtuple('Args', ['exc_type', 'exc_value', 'exc_traceback', 'thread'])
sys.excepthook = lambda type, value, traceback: excepthook(Args(type, value, traceback, threading.current_thread()))
