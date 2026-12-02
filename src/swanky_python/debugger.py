import _thread
import inspect
import sys
import threading
import traceback
from collections import namedtuple
from functools import wraps
from itertools import takewhile
from queue import Queue
from typing import Any

from more_itertools.recipes import nth
from sexpdata import Symbol

from . import server
from .inspector import inspect_object, reset_inspector
from .rpc import tag_gen
from .swank import inspect_presentation, interactive_eval
from .swank_common import (Abort, Backtrace, backtraces, current_thread_id,
                           defslimefun, emacs_location, ipython, is_connected,
                           python_eval, repr, request, swank_send,
                           swank_write_string, wait_for_event)

initial_frame_count = 20
Args = namedtuple('Args', ['exc_type', 'exc_value', 'exc_traceback', 'thread'])


restarts_for_thread: dict[int, Queue] = {}


@defslimefun('swank')
def debugger_info_for_emacs(start, end, restarts=None):
    return [debugger_condition_for_emacs(),
            restarts or [['abort', "Exit debugger, returning to top level."]],
            backtrace(start, end),
            [request.id]]


def debugger_condition_for_emacs():
    backtrace = backtraces[request.thread]
    exception = backtrace.exception
    if isinstance(exception, SyntaxError):
        msg = f'''  File "{exception.filename}", line {exception.lineno}
    {exception.text}{" " * (3 + exception.offset)}^
{exception.msg}'''
    else:
        msg = str(exception)
        if backtrace.chained:
            msg += "\n"
            for e in backtrace.chained:
                msg += f"\nCaused: {e}"

    return [msg, f"   [Exception of type {type(exception).__name__}"
            f" in thread {threading.current_thread().name}]", None]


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
    for frame_no, frame in enumerate(backtraces[request.thread].frames[start:end], start=start):
        yield [frame_no, format_frame_funcall(frame), {'restartable': True}]


def frame_locals(id):
    for key, value in backtraces[request.thread].frames[id].f_locals.items():
        yield {'name': key,
               'id': 0,
               'value': repr(value)}


@defslimefun('swank/backend')
def frame_var_value(frame_id, var_id):
    return nth(backtraces[request.thread].frames[frame_id].f_locals.values(), var_id)


def start_debugger(exception, native_id, frames, restarts=None, chained=None):
    if len(backtraces) > 12:
        swank_write_string(traceback.format_exc(5))
        server.send_result({'abort': "Exception, but too many sldb buffers already open"})
        return

    # filter swank frames from backtrace
    frames = list(takewhile(lambda frame:
                            frame.f_globals['__name__'] not in ['swanky_python.swank_common',
                                                                'importlib._bootstrap'],
                            frames))
    request.thread = native_id
    if not hasattr(request, 'id'):
        request.id = None
    backtraces[request.thread] = Backtrace(exception, frames, request.id, chained)

    swank_send([Symbol(':debug'), request.thread, 1,
                *debugger_info_for_emacs(0, initial_frame_count, restarts=restarts)])
    swank_send([Symbol(':debug-activate'), request.thread, 1, None])


@defslimefun('swank')
def sldb_abort():
    if request.thread in restarts_for_thread:
        q = restarts_for_thread[request.thread]
        q.put('abort')

    swank_send([Symbol(':debug-return'), request.thread, 1, False])
    del backtraces[request.thread]
    raise Abort(f"thread {request.thread}")


@defslimefun('swank')
def throw_to_toplevel():
    sldb_abort()


@defslimefun('swank')
def eval_string_in_frame(string, frame_id, package, _lines=None, _width=None):
    frame = backtraces[request.thread].frames[frame_id]
    return interactive_eval(string, globals=frame.f_globals, locals=frame.f_locals)


@defslimefun('swank')
def frame_package_name(frame_id):
    frame = backtraces[request.thread].frames[frame_id]
    module = frame.f_globals['__name__']
    function = frame.f_code.co_name
    if function != '<module>':
        return module + '.' + function
    else:
        return module


@defslimefun('swank')
def frame_locals_and_catch_tags(frame_id):
    return [frame_locals(frame_id), None]


@defslimefun('swank')
def frame_source_location(frame_id):
    info = inspect.getframeinfo(backtraces[request.thread].frames[frame_id])

    return emacs_location(info.filename, info.positions.lineno, info.positions.col_offset,
                          info.positions.end_lineno, info.positions.end_col_offset)


@defslimefun('swank')
def invoke_nth_restart_for_emacs(_level, n):
    if request.thread in restarts_for_thread:
        swank_send([Symbol(':debug-return'), request.thread, 1, False])
        del backtraces[request.thread]
        q = restarts_for_thread[request.thread]
        q.put(n)
        raise Abort('nil')
    else:
        sldb_abort()


@defslimefun('swank')
def inspect_frame_var(frame, var):
    return inspect_presentation([Symbol(':frame-var'), request.thread, frame, var],
                                True)


@defslimefun('swank')
def inspect_in_frame(string, index):
    frame = backtraces[request.thread].frames[index]
    obj = python_eval(string, frame.f_globals, frame.f_locals)
    reset_inspector()
    return inspect_object(obj)


def debug_thread(thread):
    """Open backtrace buffer for thread."""
    try:
        frame = sys._current_frames()[thread.ident]
    except KeyError:
        raise Exception("Frame not found for thread.")
    start_debugger(Exception("Interrupt from Emacs"), thread.native_id,
                   [frame for frame, _lineno in traceback.walk_stack(frame)])


def traceback_frames(tb):
    return reversed([frame for frame, _lineno in traceback.walk_tb(tb)])


@defslimefun
def load_pydumpling(filename):
    """Open pydumpling file in slime debugger"""
    import pydumpling
    from pydumpling.debug_dumpling import mock_inspect
    dumpling = pydumpling.load_dumpling(filename)
    mock_inspect()

    try:
        exc = dumpling['exc_extra']['exc_value']
    except KeyError:
        exc = Exception("Pydumpling traceback")
    start_debugger(exc,
                   0,
                   traceback_frames(dumpling['traceback']))


def excepthook(args, restarts=None):
    if args.exc_type == SystemExit:
        return

    chained = []
    e = args.exc_value
    while True:
        parent = e.__cause__
        if parent is None and not e.__suppress_context__:
            parent = e.__context__
        if parent:
            chained.append(e)
            e = parent
        else:
            break

    start_debugger(e, args.thread.native_id,
                   traceback_frames(e.__traceback__),
                   restarts=restarts, chained=chained)


def sys_excepthook(type, value, traceback, restarts=None):
    excepthook(Args(type, value, traceback, threading.current_thread()), restarts=restarts)


def ipython_excepthook(shell, etype, value, tb, tb_offset=None):
    sys_excepthook(etype, value, tb)

    shell.showtraceback((etype, value, tb),
                        tb_offset=tb_offset)


def set_excepthook():
    threading.excepthook = excepthook
    sys.excepthook = sys_excepthook
    if ipython:
        ipython.set_custom_exc((Exception,), ipython_excepthook)


def unset_excepthook():
    threading.excepthook = threading.__excepthook__
    sys.excepthook = sys.__excepthook__
    if ipython:
        ipython.set_custom_exc((), None)


def restart(func):
    """Get a backtrace buffer if function fails, allowing to fix the function and
    retry without losing state."""
    @wraps(func)
    def swank_wrapped(*args, **kwargs):
        if is_connected():
            try:
                return func(*args, **kwargs)
            except Exception as e:
                request.thread = current_thread_id()
                name = func.__name__
                restarts = [['retry', "Retry function " + name],
                            ['continue', "Continue execution, returning None from " + name],
                            ['use value', "Continue execution, prompt for a value to return from " + name],
                            ['reraise', "Reraise the exception"],
                            ['abort', "Exit thread"]]
                q = Queue()
                restarts_for_thread[request.thread] = q
                sys_excepthook(*sys.exc_info(), restarts=restarts)
                restart = q.get()
                match restart:
                    case 0:
                        return swank_wrapped(*args, **kwargs)
                    case 1:
                        return None
                    case 2:
                        tag_id = next(tag_gen)
                        swank_send([Symbol(':read-from-minibuffer'),
                                    request.thread, tag_id, "Use value: ", ""])
                        response = wait_for_event([Symbol(':emacs-return'),
                                                   request.thread, tag_id, Any])
                        return python_eval(response[3])
                    case 3:
                        raise
                    case 4 | 'abort':
                        server.send_result({'abort': repr(e)})
                        _thread.exit()
        else:
            return func(*args, **kwargs)
    return swank_wrapped
