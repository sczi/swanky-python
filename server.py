import logging
import socket
from itertools import batched, dropwhile, takewhile

import cl
import swank
import swank_common
import swank_repl
import swank_trace_buffer
import swank_trace_dialog
from sexpdata import Quoted, Symbol
from swank_common import Abort, NoResponse, pyname, swank_recv, swank_send


# these imports just add functions to swank_environment
cl, swank, swank_repl, swank_trace_dialog, swank_trace_buffer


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


def handle_msg(msg):
    if msg[0] == Symbol(':emacs-rex'):
        form, swank_common.module, thread, swank_common.id = msg[1:]
        try:
            result = {'ok': swank_eval(form)}
            print("got ok result for:", form, result)
        except Abort as a:
            result = {'abort': a}
        except NoResponse:
            result = None
        except Exception as e:
            logging.exception("error for slime command: %s", form)
            result = {'ok': {'error': str(e)}}

        if result:
            swank_send([Symbol(':return'), result, swank_common.id])
    else:
        logging.warn("unknown message: %s", msg)


def start():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        s.bind(("127.0.0.1", 8000))
        s.listen()

        with s.accept()[0] as swank_common.connection:
            while msg := swank_recv():
                handle_msg(msg)
