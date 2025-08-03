import asyncio
import inspect
import logging
import socket
import sys
from itertools import batched, dropwhile, takewhile
from pathlib import Path
from threading import Thread

from more_itertools import last
from sexpdata import Quoted, Symbol

from . import (autoimport, breakpoints, cl, completions,  # noqa: F401
               debugger, swank, swank_common, swank_help, swank_repl,
               swank_trace_buffer, swank_trace_dialog)
from .swank_common import (Abort, filename_to_module_name, is_connected,
                           pyname, swank_recv, swank_send)

sock = None


def swank_eval(form):
    if isinstance(form, (int, str, bool, Symbol)):
        return form
    elif isinstance(form, Quoted):
        return form.x
    elif form:
        function = swank_common.swank_environment.get(form[0])
        if function is None:
            raise NotImplementedError("swank function not implemented: " + form[0])

        def not_keyword(form):
            return not (isinstance(form, Symbol) and form.startswith(':'))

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
    # the only case this should be None is when Aborting an exception
    # that occured in code started outside a emacs request, in which case
    # we don't want to return anything
    if swank_common.id:
        swank_send([Symbol(':return'), result, swank_common.id])


def handle_msgs():
    while msg := swank_recv():
        if msg[0] == Symbol(':emacs-rex'):
            form, swank_common.module, swank_common.thread, swank_common.id = msg[1:]

            # from sldb-reinitialize or sometimes other requests can come with thread t
            # and expect to use the most recently added backtrace
            # nothing else uses the value of thread besides the debug/backtrace code
            if swank_common.thread is True:
                swank_common.thread = last(debugger.backtraces.keys(), True)

            if '/' in swank_common.module:
                swank_common.module = filename_to_module_name(swank_common.module)
                if swank_common.module not in sys.modules:
                    if str(form[0]) not in ['swank:compile-file-for-emacs', 'swank:load-file']:
                        send_result({'abort': "module not loaded: " + swank_common.module})
                        continue

            try:
                send_result({'ok': swank_eval(form)})
            except Abort as a:
                send_result({'abort': str(a)})
        else:
            logging.warn("unknown message: %s", msg)


def spawn_swank_thread():
    Thread(target=handle_msgs, name="Swank").start()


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
        debugger.set_excepthook()
        spawn_swank_thread()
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
    Thread(target=swank_accept_connection, name="Swank connection listener").start()
    return port


def stop():
    sys.monitoring.free_tool_id(3)

    if sock:
        sock.close()

    if swank_common.connection:
        debugger.unset_excepthook()
        swank_common.connection.close()
