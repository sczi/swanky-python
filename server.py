import logging
import socket

from sexpdata import Quoted, Symbol

import cl
import swank
import swank_repl
import swank_common
from swank_common import swank_recv, swank_send

cl, swank, swank_repl  # these imports just add functions to swank_environment


def swank_eval(form):
    if isinstance(form, Symbol):
        return swank_common.swank_environment[form]
    elif isinstance(form, (int, str, bool)):
        return form
    elif isinstance(form, Quoted):
        return form.x
    elif form:
        function = swank_common.swank_environment[form[0]]
        args = form[1:]
        if not form[0] in swank_common.swank_macros:
            args = map(swank_eval, args)
        return function(*args)


def start():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        s.bind(("127.0.0.1", 8000))
        s.listen()

        with s.accept()[0] as swank_common.connection:
            while msg := swank_recv():
                if msg[0] == Symbol(':emacs-rex'):
                    form, swank_common.module, thread, id = msg[1:]
                    try:
                        result = swank_eval(form)
                    except Exception as e:
                        logging.exception("error for slime command: %s", form)
                        result = {"error": str(e)}
                    swank_send([Symbol(':return'), {'ok': result}, id])
                else:
                    logging.warn("unknown message: %s", msg)
