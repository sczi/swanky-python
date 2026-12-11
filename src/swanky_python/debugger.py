import bdb
import inspect
import linecache
import os
import sys
import threading
import traceback
from collections import namedtuple
from contextlib import contextmanager
from functools import wraps
from itertools import takewhile
from queue import Queue
from types import CodeType
from typing import Any

from sexpdata import Symbol

from . import inspector, server
from .inspector import inspect_object, reset_inspector
from .rpc import tag_gen
from .swank import _swank_pprint, disassemble, inspect_presentation, interactive_eval
from .swank_common import (Abort, Backtrace, backtraces, current_thread_id,
                           defslimefun, emacs_location, flush_output, ipython,
                           is_connected, isdunder, lines_moved, python_eval, repr,
                           request, send_and_wait, sldb_frame, sldb_local, source_lines,
                           swank_send, swank_write_string)

initial_frame_count = 20
max_backtraces = 12
Args = namedtuple('Args', ['exc_type', 'exc_value', 'exc_traceback', 'thread'])


restarts_for_thread: dict[int, Queue] = {}

# frames from here outwards are swank running the user's code
swank_modules = ['swanky_python.swank_common', 'importlib._bootstrap']


class Paused(Exception):
    """Not an error, but the reason a running thread is stopped in sldb."""


paused_restarts = [['continue', "Continue execution."],
                   ['step', "Step to the next line, entering calls."],
                   ['next', "Step to the next line, over calls."],
                   ['out', "Run until this function returns."],
                   ['abort', "Abort execution."]]


def is_paused(thread):
    return thread in backtraces and isinstance(backtraces[thread].exception, Paused)


def user_frames(frames):
    return list(takewhile(lambda frame: frame.f_globals.get('__name__') not in swank_modules,
                          frames))


def format_user_exception(e):
    """Format exception `e` like a traceback, without the frames of swank
    running the user's code."""
    frames = [f for f, _ in traceback.walk_tb(e.__traceback__)]
    tb = e.__traceback__
    for _ in range(len(frames) - len(user_frames(reversed(frames)))):
        tb = tb.tb_next
    return ''.join(traceback.format_exception(type(e), e, tb))


@defslimefun('swank')
def debugger_info_for_emacs(start, end, restarts=None):
    # like sldb-prune-initial-frames, leave swank's frames for --more--
    end = min(end, len(user_frames(backtraces[request.thread].frames)) or end)
    return [debugger_condition_for_emacs(),
            restarts or [['abort', "Exit debugger, returning to top level."]],
            backtrace(start, end),
            [request.id]]


def debugger_condition_for_emacs():
    backtrace = backtraces[request.thread]
    exception = backtrace.exception
    if isinstance(exception, Paused):
        return [str(exception), f"   [Paused in thread {threading.current_thread().name}]",
                [[Symbol(':paused-at-frame'), 0]]]

    if isinstance(exception, SyntaxError):
        msg = f'''  File "{exception.filename}", line {exception.lineno}
    {exception.text}{" " * (3 + exception.offset)}^
{exception.msg}'''
    else:
        msg = str(exception)
        above = exception
        for e in backtrace.chained or []:
            link = ("The above exception was the direct cause of the following exception:"
                    if e.__cause__ is above else
                    "During handling of the above exception, another exception occurred:")
            msg += f"\n\n{link}\n\n{type(e).__name__}: {e}"
            above = e

    return [msg, f"   [Exception of type {type(exception).__name__}"
            f" in thread {threading.current_thread().name}]", None]


def format_frame_funcall(frame):
    """Returns a string of the function call for frame with arg values."""
    func_name = frame.f_code.co_name
    if func_name == '<module>':  # its locals are the variables of this module
        return f"<module {frame.f_globals.get('__name__')}>"

    args, varargs, keywords, locals = inspect.getargvalues(frame)
    arglist = [f"{arg} = {repr(locals[arg])}" for arg in args
               if arg in locals]  # it may have been deleted
    if varargs in locals:
        arglist.append(f"*{varargs} = {repr(locals[varargs])}")
    if keywords in locals:
        arglist.append(f"**{keywords} = {repr(locals[keywords])}")

    return f"{func_name}({', '.join(arglist)})"


@defslimefun('swank')
def backtrace(start, end):
    for frame_no, frame in enumerate(backtraces[request.thread].frames[start:end], start=start):
        yield [frame_no, format_frame_funcall(frame), {'restartable': True}]


def local_group(name, value):
    """Where to list a module's variable, those likely to be of interest first."""
    if name == '_':
        return 2
    if isdunder(name):
        return 5
    try:
        if inspect.isclass(value) or inspect.isroutine(value):
            return 3
        if inspect.ismodule(value):
            return 4
    except Exception:  # e.g. a weakref.proxy whose object is gone
        pass
    return 1 if name.startswith('_') else 0


def frame_locals(id):
    frame = sldb_frame(id)
    variables = list(frame.f_locals.items())
    if frame.f_code.co_name == '<module>':
        variables.sort(key=lambda item: local_group(*item))
    backtraces[request.thread].shown_locals[id] = [name for name, _ in variables]
    for name, value in variables:
        yield {'name': name,
               'id': 0,
               'value': repr(value)}


@defslimefun('swank/backend')
def frame_var_value(frame_id, var_id):
    return sldb_local(frame_id, var_id)


def start_debugger(exception, native_id, frames, restarts=None, chained=None):
    if len(backtraces) > max_backtraces:
        swank_write_string(traceback.format_exc(5))
        server.send_result({'abort': "Exception, but too many sldb buffers already open"})
        return

    frames = list(frames)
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
    backtraces.pop(request.thread, None)  # it may have just moved on
    raise Abort(f"thread {request.thread}")


@defslimefun('swank')
def throw_to_toplevel():
    sldb_abort()


@defslimefun('swank')
def eval_string_in_frame(string, frame_id, package, _lines=None, _width=None):
    frame = sldb_frame(frame_id)
    return interactive_eval(string, globals=frame.f_globals, locals=frame.f_locals)


@defslimefun('swank')
def pprint_eval_string_in_frame(string, frame_id, package, _lines=None, _width=None):
    frame = sldb_frame(frame_id)
    return _swank_pprint([[python_eval(string, frame.f_globals, frame.f_locals), True]])


@defslimefun('swank')
def frame_package_name(frame_id):
    frame = sldb_frame(frame_id)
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
    frame = sldb_frame(frame_id)
    info = inspect.getframeinfo(frame)
    try:
        moved = lines_moved(frame, source_lines(info.filename))
    except OSError:  # e.g. the generated __init__ of a dataclass
        return [Symbol(':error'), f"No source for {info.filename}"]

    def line_and_col(lineno, byte_col):
        line = linecache.getline(info.filename, lineno + moved)
        return lineno + moved, len(line.encode()[:byte_col].decode(errors='ignore'))

    pos = info.positions
    start = line_and_col(pos.lineno, pos.col_offset)
    end = line_and_col(pos.end_lineno, pos.end_col_offset)
    if frame_id == 0 and is_paused(request.thread):
        # about to run this line, so the current instruction is only its start
        lineno = frame.f_lineno + moved
        line = linecache.getline(info.filename, lineno)
        start = lineno, len(line) - len(line.lstrip())
        end = lineno, len(line.rstrip())

    return emacs_location(info.filename, *start, *end)


@defslimefun('swank')
def sldb_disassemble(frame_id):
    """Bytecode of the frame's code, with an arrow at its current instruction."""
    frame = sldb_frame(frame_id)
    code = frame.f_code
    if not isinstance(code, CodeType):  # pydumpling doesn't save the bytecode
        raise Abort(f"no bytecode for {code.co_name}")
    return disassemble(code.co_qualname, code, frame.f_lasti)


@defslimefun('swank')
def invoke_nth_restart_for_emacs(_level, n):
    if is_paused(request.thread):
        name, _description = paused_restarts[n]
        resume(name)
        raise Abort('nil')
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
    frame = sldb_frame(index)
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

    root, *chained = exception_chain(args.exc_value)
    start_debugger(root, args.thread.native_id, chained_frames([root, *chained]),
                   restarts=restarts, chained=chained)


def exception_chain(e):
    """The exceptions that led to `e`, root first and `e` last, as Python
    prints them."""
    chain = []
    while e is not None and e not in chain:
        chain.append(e)
        e = e.__cause__ or (None if e.__suppress_context__ else e.__context__)
    return chain[::-1]


def chained_frames(chain):
    """The frames of the exceptions in `chain`, root first, as one stack,
    innermost first: each exception's traceback starts in the frame that caught
    it, so splice it in there in place of the frames of the exception after it."""
    frames = []
    for e in reversed(chain):
        inner = [frame for frame, _ in traceback.walk_tb(e.__traceback__)]
        if not frames:
            frames = inner
        elif inner and inner[0] in frames:
            frames = frames[:frames.index(inner[0])] + inner
    return frames[::-1]


def sys_excepthook(type, value, traceback, restarts=None):
    excepthook(Args(type, value, traceback, threading.current_thread()), restarts=restarts)


def ipython_excepthook(shell, etype, value, tb, tb_offset=None):
    sys_excepthook(etype, value, tb)

    shell.showtraceback((etype, value, tb),
                        tb_offset=tb_offset)


class Stepper(bdb.Bdb):
    """Steps the current thread as directed from its sldb buffer.

    Monitoring events are only on while stepping, and only for one thread at a
    time: that of `Stepper.current`."""

    current = None

    def __init__(self, frame):
        super().__init__(skip=[*swank_modules, __name__, 'threading'], backend='monitoring')
        self.reset()
        self.thread = current_thread_id()
        self.raising = None
        # bdb no longer recognizes a thread by the time threading's own frames return
        self.outermost = [frame, *(f for f in user_frames(f for f, _ in traceback.walk_stack(frame))
                                   if f.f_globals.get('__name__') != 'threading')][-1]
        self.botframe = self.outermost.f_back

    def start_trace(self):
        Stepper.current = self
        super().start_trace()

    def stop_trace(self):
        if Stepper.current is self:
            Stepper.current = None
            super().stop_trace()

    def user_line(self, frame):
        self.raising = None
        self.pause(frame, "Step")

    def user_exception(self, frame, exc_info):
        if self.stopframe in [f for f, _ in traceback.walk_stack(frame.f_back)]:
            return  # StopIteration inside something the stepped coroutine awaits
        self.raising = frame
        self.pause(frame, f"Raised {exc_info[0].__name__}: {exc_info[1]}")

    def user_return(self, frame, value):
        if frame is not self.raising:
            self.pause(frame, f"{frame.f_code.co_name} returned {repr(value)}")

    def dispatch_return(self, frame, value):
        super().dispatch_return(frame, value)
        if frame is self.outermost:  # don't go on into swank, which reuses its threads
            self.stop_trace()
        return self.trace_dispatch

    def pause(self, frame, reason):
        """Show `frame` in sldb, then do what the user says."""
        match wait_in_sldb(frame, reason):
            case 'step', _:
                self.set_step()
            case 'next', selected:
                self.set_next(selected)
            case 'out', selected:
                self.set_return(selected)
            case 'continue', _:
                self.set_continue()
                return
            case 'abort' | ('abort', _):
                self.stop_trace()
                raise SystemExit("aborted from sldb")

        for f, _ in traceback.walk_stack(frame):
            f.f_trace = self.trace_dispatch
            if f is self.outermost:
                break
        self.start_trace()  # again, as another thread may have been stepped meanwhile


def wait_in_sldb(frame, reason):
    """Show this thread, stopped at `frame`, in sldb until told how to go on."""
    thread = current_thread_id()
    if is_paused(thread) or len(backtraces) > max_backtraces or not is_connected():
        return 'continue', None
    saved = vars(request).copy()
    restarts_for_thread[thread] = q = Queue()
    try:
        flush_output()
        start_debugger(Paused(reason), thread, [f for f, _ in traceback.walk_stack(frame)],
                       restarts=paused_restarts)
        if not hasattr(request, 'module'):  # not a thread of swank
            request.module = frame.f_globals.get('__name__')
        inspector.refresh()
        return q.get()
    finally:
        del restarts_for_thread[thread]
        vars(request).clear()
        vars(request).update(saved)


def pause_at(frame):
    """Open sldb at `frame` of this thread, as it reached a breakpoint."""
    # ignore those in a __repr__ called by sldb, and in code run by an LLM
    if is_paused(current_thread_id()) or request.is_ai_request:
        return
    if Stepper.current and Stepper.current.thread == current_thread_id():
        Stepper.current.stop_trace()
    Stepper(frame).pause(frame, "Breakpoint")


def breakpoint_hook(*_args, **_kwargs):
    """Make breakpoint() open sldb."""
    pause_at(sys._getframe(1))


def resume(command, frame_id=0):
    """Have the paused thread carry out `command`, the name of a paused restart."""
    if not is_paused(request.thread):
        raise Abort("thread is not paused")
    frame = sldb_frame(frame_id)
    del backtraces[request.thread]
    stepping = command in ('step', 'next', 'out')  # so Emacs keeps the buffer open
    swank_send([Symbol(':debug-return'), request.thread, 1, stepping])
    restarts_for_thread[request.thread].put((command, frame))


@defslimefun('swank')
def sldb_step(frame_id):
    resume('step', frame_id)


@defslimefun('swank')
def sldb_next(frame_id):
    resume('next', frame_id)


@defslimefun('swank')
def sldb_out(frame_id):
    resume('out', frame_id)


@defslimefun('swank')
def sldb_continue():
    """SLIME takes a normal return to mean there is no continue restart."""
    if is_paused(request.thread):
        resume('continue')
        raise Abort('nil')


@contextmanager
def hooks():
    """Debug with Emacs while connected. Afterwards let paused threads run on."""
    set_excepthook()
    try:
        yield
    finally:
        unset_excepthook()
        if stepper := Stepper.current:
            stepper.stop_trace()  # or its thread would pause with no one to resume it
        for thread in list(backtraces):
            if is_paused(thread):
                del backtraces[thread]
                restarts_for_thread[thread].put(('continue', None))


original_hooks = []  # (module, name, hook) of those we replaced


def set_hook(module, name, hook):
    original_hooks.append((module, name, getattr(module, name)))
    setattr(module, name, hook)


def set_excepthook():
    if 'PYTHONBREAKPOINT' not in os.environ:
        set_hook(sys, 'breakpointhook', breakpoint_hook)
    set_hook(threading, 'excepthook', excepthook)
    set_hook(sys, 'excepthook', sys_excepthook)
    if ipython:
        ipython.set_custom_exc((Exception,), ipython_excepthook)


def unset_excepthook():
    """Restore the original hooks. Does nothing more if called again."""
    while original_hooks:
        setattr(*original_hooks.pop())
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
                try:
                    sys_excepthook(*sys.exc_info(), restarts=restarts)
                    restart = q.get()
                finally:
                    del restarts_for_thread[request.thread]
                match restart:
                    case 0:
                        return swank_wrapped(*args, **kwargs)
                    case 1:
                        return None
                    case 2:
                        tag_id = next(tag_gen)
                        response = send_and_wait([Symbol(':read-from-minibuffer'),
                                                  request.thread, tag_id, "Use value: ", ""],
                                                 [Symbol(':emacs-return'),
                                                  request.thread, tag_id, Any])
                        return python_eval(response[3])
                    case 3:
                        raise
                    case 4 | 'abort':
                        raise SystemExit(repr(e))
        else:
            return func(*args, **kwargs)
    return swank_wrapped
