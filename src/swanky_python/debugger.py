import inspect
import sys
import threading
import traceback
from collections import namedtuple
from itertools import takewhile

from more_itertools.recipes import nth
from sexpdata import Symbol

from . import server, swank_common
from .inspector import inspect_object, reset_inspector
from .swank import inspect_presentation, interactive_eval
from .swank_common import (Abort, Backtrace, backtraces, defslimefun,
                           emacs_location, python_eval, repr, swank_send,
                           swank_write_string)

initial_frame_count = 20
Args = namedtuple('Args', ['exc_type', 'exc_value', 'exc_traceback', 'thread'])


@defslimefun('swank')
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
        return repr(obj)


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


@defslimefun('swank')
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
    if len(backtraces) > 12:
        swank_write_string(traceback.format_exc(5))
        server.send_result({'abort': "Exception, but too many sldb buffers already open"})
        return

    # filter swank frames from backtrace
    frames = list(takewhile(lambda frame:
                            frame.f_globals['__name__'] not in ['swanky_python.swank_common',
                                                                'importlib._bootstrap'],
                            frames))
    swank_common.thread = native_id
    backtraces[swank_common.thread] = Backtrace(exception, frames, swank_common.id)

    swank_common.swank_send([Symbol(':debug'), swank_common.thread, 1,
                             *debugger_info_for_emacs(0, initial_frame_count)])
    swank_common.swank_send([Symbol(':debug-activate'), swank_common.thread, 1, None])


@defslimefun('swank')
def sldb_abort():
    swank_send([Symbol(':return'), {'abort': None}, swank_common.id])
    swank_send([Symbol(':debug-return'), swank_common.thread, 1, False])
    swank_common.id = backtraces[swank_common.thread].id
    msg = repr(backtraces[swank_common.thread].exception)
    del backtraces[swank_common.thread]
    raise Abort(msg)


@defslimefun('swank')
def throw_to_toplevel():
    sldb_abort()


@defslimefun('swank')
def eval_string_in_frame(string, frame_id, package, _lines=None, _width=None):
    frame = backtraces[swank_common.thread].frames[frame_id]
    return interactive_eval(string, globals=frame.f_globals, locals=frame.f_locals)


@defslimefun('swank')
def frame_package_name(frame_id):
    return backtraces[swank_common.thread].frames[frame_id].f_globals['__name__']


@defslimefun('swank')
def frame_locals_and_catch_tags(frame_id):
    return [frame_locals(frame_id), None]


@defslimefun('swank')
def frame_source_location(frame_id):
    info = inspect.getframeinfo(backtraces[swank_common.thread].frames[frame_id])

    return emacs_location(info.filename, info.positions.lineno, info.positions.col_offset,
                          info.positions.end_lineno, info.positions.end_col_offset)


@defslimefun('swank')
def invoke_nth_restart_for_emacs(_level, _n):
    sldb_abort()


@defslimefun('swank')
def inspect_frame_var(frame, var):
    return inspect_presentation([Symbol(':frame-var'), swank_common.thread, frame, var],
                                True)


@defslimefun('swank')
def inspect_in_frame(string, index):
    frame = backtraces[swank_common.thread].frames[index]
    obj = python_eval(string, frame.f_globals, frame.f_locals)
    reset_inspector()
    return inspect_object(obj)


def excepthook(args):
    if args.exc_type == SystemExit:
        return

    start_debugger(args.exc_value, args.thread.native_id,
                   reversed([frame for frame, _lineno in traceback.walk_tb(args.exc_traceback)]))

    if args.thread.name == 'Swank':
        server.spawn_swank_thread()


def sys_excepthook(type, value, traceback):
    excepthook(Args(type, value, traceback, threading.current_thread()))


def set_excepthook():
    threading.excepthook = excepthook
    sys.excepthook = sys_excepthook


def unset_excepthook():
    threading.excepthook = threading.__excepthook__
    sys.excepthook = sys.__excepthook__
