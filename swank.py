import ast
import contextlib
import inspect
import io
import logging
import os
import re
import socket
import sys
import threading
from pprint import pprint
from typing import Any

import jedi
import sexpdata
import wat
from sexpdata import Quoted, Symbol

presentations: list[Any] = []

swank_environment: dict[Symbol, Any] = {}
swank_macros: set[Symbol] = set()


def lisp_name(func, arg):
    if ':' in arg:
        return Symbol(arg)
    kebab_name = func.__name__.replace('_', '-')
    if kebab_name.startswith('-'):
        kebab_name = ':' + kebab_name[1:]
    return Symbol(arg + ':' + kebab_name)


def defslimefun(arg):
    if callable(arg):
        return defslimefun('swank')(arg)

    def decorator(func):
        swank_environment[lisp_name(func, arg)] = func
        return func
    return decorator


def defslimemacro(arg):
    if callable(arg):
        return defslimemacro('swank')(arg)

    def decorator(func):
        full_name = lisp_name(func, arg)
        swank_environment[full_name] = func
        swank_macros.add(full_name)
        return func
    return decorator


@defslimefun
def connection_info():
    uname = os.uname()
    return {
        "pid": os.getpid(),
        "style": Symbol(":spawn"),
        "encoding": {"coding-systems": ["utf-8-unix", "iso-latin-1-unix"]},
        "lisp-implementation": {
            "type": "PYTHON",
            "name": "python",
            "version": sys.version,
            "program": sys.executable,
        },
        "machine": {
            "instance": uname.nodename,
            "type": uname.machine,
            "version": uname.version,
        },
        "modules": list(sys.modules.keys()),
        "package": {"name": __name__, "prompt": ">>>"},
        "version": "2.31.git",
    }


@defslimefun('cl')
def progn(*args):
    return args[-1]


@defslimemacro('cl')
def push(item, place):
    swank_environment.setdefault(place, []).append(item)


@defslimefun
def swank_require(contribs):
    return contribs


@defslimefun
def init_presentations():
    pass


@defslimefun('swank-repl')
def create_repl(_target):
    # _target is always nil
    return [__name__, __name__]


def current_thread_id():
    return threading.get_native_id()


@defslimefun('swank-repl')
def listener_eval(string):
    dict = sys.modules[module].__dict__
    last_expr, result, io_output = None, None, ""

    string = re.sub(r"#.\(swank:lookup-presented-object-or-lose (\d+).\)",
                    r"lookup_presented_object(\1)",
                    string)

    logging.info("evaling: %s", string)

    try:
        parsed = ast.parse(string, '<repl>')
        if parsed.body and isinstance(parsed.body[-1], ast.Expr):
            last_expr = parsed.body.pop()
        with io.StringIO() as out, contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            exec(compile(parsed, '<repl>', 'exec'), dict)
            if last_expr:
                result = eval(compile(ast.Expression(last_expr.value), '<repl>', 'eval'), dict)
            io_output = out.getvalue()
    except Exception as e:
        result = e

    if io_output:
        swank_send([Symbol(':write-string'), io_output, None, current_thread_id()])
        assert swank_recv() == [Symbol(':write-done'), current_thread_id()]

    if result is not None:
        presentation_id = len(presentations)
        presentations.append(result)
        swank_send([Symbol(':presentation-start'),
                    presentation_id,
                    Symbol(':repl-result')])
        swank_send([Symbol(':write-string'), str(result), Symbol(':repl-result')])
        swank_send([Symbol(':presentation-end'),
                    presentation_id,
                    Symbol(':repl-result')])
        swank_send([Symbol(':write-string'), '\n', Symbol(':repl-result')])


@defslimefun
def _menu_choices_for_presentation_id(id):
    pass


@defslimefun
def _describe_to_string(object):
    """Return string describing object."""
    return wat.str.gray(object)


@defslimefun
def lookup_presented_object(id):
    """Return object associated with presentation ID."""
    return presentations[id]


@defslimefun
def _swank_pprint(values):
    with io.StringIO() as s:
        for value in values:
            pprint(value, stream=s)
        return s.getvalue()


@defslimefun('cl:list')
def cl_list(*items):
    return items


@defslimefun
def fuzzy_completions(prefix, module):
    """Use jedi to get completions."""
    try:
        completions = [(completion.name, None, None, completion.type)
            for completion in jedi.Script(code=prefix).complete(1, len(prefix), fuzzy=True)]
    except Exception:
        logging.exception("jedi failed to complete: %s", prefix)
        completions = []

    return [completions,
            # interrupted-p always nil
            None]


@defslimefun
def operator_arglist(name, module):
    """Returns the arglist if name is a function."""
    name += "("
    if signatures := jedi.Script(code=name).get_signatures(1, len(name)):
        return signatures[0].to_string()


@defslimefun
def find_definition_for_thing(object):
    """Returns source location for object."""
    file = inspect.getsourcefile(object)
    line = inspect.getsourcelines(object)[1]
    snippet = inspect.getsource(object)
    with open(file) as f:
        for _ in range(line):
            f.readline()
        position = f.tell()

    return [Symbol(':location'),
            {"file": file},
            {"position": position},
            {"snippet": snippet}]


def swank_recv():
    if length := connection.recv(6):
        length = int(length.decode(), 16)
        msg = connection.recv(length).decode()
        return sexpdata.loads(msg)


def swank_send(response):
    encoded = sexpdata.dumps(response).encode()
    connection.sendall(f"{len(encoded):06x}".encode())
    connection.sendall(encoded)


def swank_eval(form):
    print(f"got lisp form: {form}")
    if isinstance(form, Symbol):
        return swank_environment[form]
    elif isinstance(form, str):
        return form
    elif isinstance(form, Quoted):
        return form.x
    elif form:
        function = swank_environment[form[0]]
        args = form[1:]
        if not form[0] in swank_macros:
            args = map(swank_eval, args)
        return function(*args)


def start_server():
    global connection, module

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        s.bind(("127.0.0.1", 8000))
        s.listen()

        with s.accept()[0] as connection:
            while msg := swank_recv():
                if msg[0] == Symbol(':emacs-rex'):
                    form, module, thread, id = msg[1:]
                    try:
                        result = swank_eval(form)
                    except Exception as e:
                        logging.exception("error for slime command: %s", form)
                        result = {"error": str(e)}
                    swank_send([Symbol(':return'), {'ok': result}, id])
                else:
                    print(f"unknown: {msg=}")


logging.basicConfig(level=logging.INFO)
start_server()
