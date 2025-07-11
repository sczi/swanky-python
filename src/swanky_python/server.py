import importlib
import inspect
import logging
import socket
import sys
from itertools import batched, dropwhile, takewhile
from threading import Thread

from sexpdata import Quoted, Symbol

from . import (cl, swank, swank_common, swank_repl, swank_trace_buffer,
               swank_trace_dialog)
from .swank_common import (Abort, filename_to_module_name, pyname, swank_recv,
                           swank_send)


def swank_eval(form):
    if isinstance(form, Symbol):
        return swank_common.swank_environment[form]
    elif isinstance(form, (int, str, bool)):
        return form
    elif isinstance(form, Quoted):
        return form.x
    elif form:
        function = swank_common.swank_environment[form[0]]

        def not_keyword(form):
            return not (isinstance(form, Symbol) and form.startswith(':'))

        positional_args = takewhile(not_keyword, form[1:])
        keyword_list = dropwhile(not_keyword, form[1:])
        is_macro = form[0] in swank_common.swank_macros

        if not is_macro:
            positional_args = map(swank_eval, positional_args)

        kwargs = {}
        for keyword, value in batched(keyword_list, 2):
            kwargs[pyname(keyword[1:])] = value if is_macro else swank_eval(value)

        return function(*positional_args, **kwargs)


def handle_msgs():
    while msg := swank_recv():
        if msg[0] == Symbol(':emacs-rex'):
            form, swank_common.module, swank_common.thread, swank_common.id = msg[1:]
            try:
                if '/' in swank_common.module:
                    swank_common.module = filename_to_module_name(swank_common.module)
                    if swank_common.module not in sys.modules:
                        importlib.invalidate_caches()
                        importlib.import_module(swank_common.module)
                result = {'ok': swank_eval(form)}
            except Abort as a:
                result = {'abort': a}

            swank_send([Symbol(':return'), result, swank_common.id])
        else:
            logging.warn("unknown message: %s", msg)


def spawn_swank_thread():
    Thread(target=handle_msgs, name="Swank").start()


def start():
    swank_common.initial_module = inspect.currentframe().f_back.f_globals.get('__name__', '__main__')
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        s.bind(("127.0.0.1", 8000))
        s.listen()

        swank_common.connection = s.accept()[0]
        spawn_swank_thread()


def stop():
    swank_common.connection.close()
