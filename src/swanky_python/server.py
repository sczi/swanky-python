import asyncio
import inspect
import logging
import os
import socket
import sys
from concurrent.futures import ThreadPoolExecutor
from itertools import batched, dropwhile, takewhile
from pathlib import Path
from queue import Queue
from threading import Thread, current_thread

from more_itertools import last
from sexpdata import Quoted, Symbol

from . import (ai, autoimport, breakpoints, cl, completions,  # noqa: F401
               debugger, inspector, profiler, refactor, rpc, swank,
               swank_common, swank_help, swank_repl, swank_trace_buffer,
               swank_trace_dialog, views)
from .swank_common import (Abort, current_thread_id, defslimefun, disconnect,
                           filename_to_module_name,
                           is_connected, msg_matches, pyname, request,
                           swank_environment, swank_recv, swank_send,
                           swank_write_string, waiting_events, waiting_lock)

try:
    from . import mcp_server
    mcp_server_available = True
except ImportError:
    mcp_server_available = False

sock = None
repl_thread = repl_id = None
interrupted_ids = set()


class KeyedExecutor:
    """Route keyed requests onto stable single-thread lanes."""

    def __init__(self, lanes=None, *, thread_name_prefix="Swank"):
        if lanes is None:
            lanes = min(32, (os.cpu_count() or 1) + 4)
        if lanes <= 0:
            raise ValueError("lanes must be positive")

        self._keyed = [
            ThreadPoolExecutor(max_workers=1,
                               thread_name_prefix=f"{thread_name_prefix}-keyed-{i}")
            for i in range(lanes)
        ]
        self._unkeyed = ThreadPoolExecutor(thread_name_prefix=f"{thread_name_prefix}-free")

    def submit(self, key, fn, /, *args, **kwargs):
        if key is True:
            return self._unkeyed.submit(fn, *args, **kwargs)
        return self._keyed[hash(key) % len(self._keyed)].submit(fn, *args, **kwargs)

    def shutdown(self, wait=True, *, cancel_futures=False):
        self._unkeyed.shutdown(wait=wait, cancel_futures=cancel_futures)
        for executor in self._keyed:
            executor.shutdown(wait=wait, cancel_futures=cancel_futures)

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        self.shutdown()


@defslimefun
def mcp_server_available_p():
    return mcp_server_available


def not_keyword(form):
    return not (isinstance(form, Symbol) and form.startswith(':'))


def swank_eval(form):
    if isinstance(form, Symbol):
        return swank_environment[form] if not_keyword(form) else form
    if isinstance(form, (int, str, bool)):
        return form
    elif isinstance(form, Quoted):
        return form.x
    elif form:
        function = swank_environment.get(form[0])
        if function is None:
            raise NotImplementedError("swank function not implemented: " + form[0])

        positional_args = list(takewhile(not_keyword, form[1:]))
        keyword_list = list(dropwhile(not_keyword, form[1:]))

        # keyword being passed as optional or positional arg, not keyword list
        if len(keyword_list) == 1:
            positional_args += keyword_list
            keyword_list = []

        is_macro = form[0] in swank_common.swank_macros

        if not is_macro:
            positional_args = map(swank_eval, positional_args)

        kwargs = {}
        for keyword, value in batched(keyword_list, 2):
            kwargs[pyname(keyword[1:])] = value if is_macro else swank_eval(value)

        return function(*positional_args, **kwargs)


def send_result(result):
    if request.id not in interrupted_ids:
        swank_send([Symbol(':return'), result, request.id])
    else:
        swank_write_string(f"\nInterrupted request {request.id} returned {result}\n")
        interrupted_ids.remove(request.id)


def handle_msg(msg):
    """Handle the :emacs-rex `msg`, replying even if swank itself fails, as
    otherwise Emacs waits on the request forever."""
    try:
        handle_request(msg)
    except BaseException as e:
        logging.exception("swank failed handling %s", msg)
        request.id = msg[-1]
        send_result({'abort': f"swank error: {e!r}"})


def handle_request(msg):
    global repl_thread, repl_id

    form, request.module, request.thread, request.id = msg[1:]

    # Emacs marks requests reloading code edited by an LLM with this prefix
    request.is_ai_request = request.module.startswith("ai-request:")
    request.module = request.module.removeprefix("ai-request:")

    # from sldb-reinitialize or sometimes other requests can come with thread t
    # and expect to use the most recently added backtrace
    # nothing else uses the value of thread besides the debug/backtrace code
    if request.thread is True:
        request.thread = last(debugger.backtraces.keys(), True)
    elif request.thread == Symbol(':repl-thread'):
        repl_thread = current_thread()
        repl_id = request.id

    try:
        # resolve a buffer's filename to its module without prompting, as most
        # requests don't need it: pydict prompts if the module is needed. AI
        # requests always need it, and their prompts are answered yes.
        if '/' in request.module:
            try:
                request.module = filename_to_module_name(
                    request.module, ask=request.is_ai_request)
            except Abort:
                if request.is_ai_request:
                    # an LLM edited a file that isn't importable, e.g. a scratch script
                    send_result({'ok': None})
                    return
        send_result({'ok': swank_eval(form)})
    except (Abort, SystemExit) as a:
        send_result({'abort': str(a)})
    except Exception as e:
        if request.is_ai_request:
            # so Emacs can report it to the LLM, rather than opening the debugger
            send_result({'abort': debugger.format_user_exception(e)})
            return
        q = Queue()
        restarts = [['abort', "Exit debugger, returning to top level."]]

        if isinstance(e, NameError):
            if list(autoimport.get_candidates(e.name)):
                restarts.insert(0, ['import', f"Select import for {e.name} and retry execution"])

        thread = current_thread_id()
        debugger.restarts_for_thread[thread] = q
        try:
            debugger.sys_excepthook(*sys.exc_info(), restarts=restarts)
            restart = q.get()
        except BaseException:
            if debugger.backtraces.pop(thread, None):  # close sldb if it opened
                swank_send([Symbol(':debug-return'), thread, 1, False])
            raise
        finally:
            del debugger.restarts_for_thread[thread]
        if isinstance(restart, int):
            restart = restarts[restart][0]

        match restart:
            case 'import':
                rpc.emacs_autoimport(e.name)
                handle_msg(msg)
            case 'abort':
                send_result({'abort': repr(e)})


def matches_waiting_event(msg):
    """Check if any send_and_wait wants this msg, return True if so"""
    with waiting_lock:
        for index, (pattern, queue) in enumerate(waiting_events):
            if msg_matches(msg, pattern):
                queue.put(msg)
                del waiting_events[index]
                return True


def executor_key_for_msg(msg):
    """Return keyed-executor key for incoming :emacs-rex `msg`.

    Requests that target a paused debugger thread run in the unkeyed pool so
    restart/inspect requests cannot deadlock behind the paused computation.
    """
    thread = msg[3]
    if thread is True or thread == Symbol(':repl-thread'):
        return True
    if isinstance(thread, int) and thread in debugger.backtraces:
        return True
    return thread


def handle_msgs():
    # the executor waits for its threads, so resume paused ones first,
    # and disconnect to wake those waiting on Emacs
    with (KeyedExecutor(thread_name_prefix="Swank") as e, debugger.hooks(),
          breakpoints.monitored()):
        try:
            while msg := swank_recv():
                if matches_waiting_event(msg):
                    continue
                elif msg[0] == Symbol(':emacs-rex'):
                    if msg[1] == [Symbol('swank:quit-lisp')]:
                        stop()
                        return
                    e.submit(executor_key_for_msg(msg), handle_msg, msg)
                elif msg == [Symbol(':emacs-interrupt'), Symbol(':repl-thread')]:
                    debugger.debug_thread(repl_thread)
                    request.id = repl_id
                    send_result({'abort': 'nil'})
                    interrupted_ids.add(repl_id)
                else:
                    logging.warn("unknown message: %s", msg)
        finally:
            disconnect()


def swank_accept_connection():
    sock.listen()
    sock.settimeout(1)
    while True:
        try:
            swank_common.connection = sock.accept()[0]
            break
        except socket.timeout:
            continue
        except OSError:
            return
    sock.close()

    try:
        slime_secret = Path("~/.slime-secret").expanduser().read_text().rstrip()
    except FileNotFoundError:
        raise Exception("Set a random ~/.slime-secret for security.")

    if str(swank_recv()) == slime_secret:
        handle_msgs()
    else:
        raise Exception("~/.slime-secret needs to be the same for both emacs and python")


def start(port=0):
    global sock

    if is_connected():
        logging.warn("swank is already running")
        return

    tool_name = sys.monitoring.get_tool(3)
    if tool_name is None:
        sys.monitoring.use_tool_id(3, "swank")
    elif tool_name != "swank":
        raise Exception("sys.monitoring tool id 3 is already in use")
    sys.monitoring.register_callback(3, sys.monitoring.events.PY_START,
                                     swank_trace_dialog.trace_entry)
    sys.monitoring.register_callback(3, sys.monitoring.events.PY_RETURN,
                                     swank_trace_dialog.trace_return)
    sys.monitoring.register_callback(3, sys.monitoring.events.PY_UNWIND,
                                     swank_trace_dialog.trace_unwind)

    swank_common.initial_module = inspect.currentframe().f_back.f_globals.get('__name__', '__main__')

    try:
        swank_common.event_loop = asyncio.get_running_loop()
        swank.list_threads_mode = 'tasks'
    except RuntimeError:
        swank_common.event_loop = None
        swank.list_threads_mode = 'threads'

    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.bind(("127.0.0.1", port))
    port = sock.getsockname()[1]
    thread = Thread(target=swank_accept_connection, name="Swank", daemon=True)
    thread.start()

    if mcp_server_available:
        mcp_server.start_mcp()

    return thread, port


def stop():
    sys.monitoring.free_tool_id(3)

    if mcp_server_available:
        mcp_server.stop_mcp()

    if sock:
        sock.close()

    if swank_common.connection:
        debugger.unset_excepthook()
        swank_common.connection.close()
