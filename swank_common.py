import ast
import contextlib
import io
import logging
import operator
import re
import threading
import traceback
import sys
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any

import sexpdata
from sexpdata import Symbol

import debugger
import server
import swank_common
from debugger import debugger_info_for_emacs, initial_frame_count


presentations: list[Any] = []

swank_environment: dict[Symbol, Any] = {}
swank_macros: set[Symbol] = set()

connection, module, id = None, None, None

repl_source: list[str] = []


def lisp_name(func):
    name = func.__name__
    if name.startswith('_'):
        name = ':' + name[1:]
    name = func.__module__ + ':' + name
    return Symbol(name.replace('_', '-'))


def pyname(name):
    """Converts lisp kebab-case to python snake_case."""
    return name.replace('-', '_')


def defslimefun(func):
    swank_environment[lisp_name(func)] = func
    return func


def defslimemacro(func):
    full_name = lisp_name(func)
    swank_environment[full_name] = func
    swank_macros.add(full_name)
    return func


def current_thread_id():
    return threading.get_native_id()


@contextmanager
def bind(module, attr, value):
    """Imitate Common Lisp dynamic binding."""
    module = sys.modules[module]
    original_value = getattr(module, attr)
    setattr(module, attr, value)
    try:
        yield
    finally:
        setattr(module, attr, original_value)


recv_queue = []


def swank_recv():
    if recv_queue:
        return recv_queue.pop()

    if length := connection.recv(6):
        length = int(length.decode(), 16)
        msg = connection.recv(length).decode()
        return sexpdata.loads(msg)


def msg_matches(msg, pattern):
    if isinstance(pattern, list):
        if len(pattern) == 0:
            return True

        first, *rest = pattern
        if first == operator.or_:
            return any(msg_matches(msg, pattern) for pattern in rest)
        else:
            return msg_matches(msg[0], first) and msg_matches(msg[1:], rest)
    elif pattern == Any:
        return True
    else:
        return msg == pattern


def wait_for_event(pattern):
    nonmatched_msgs = []
    while msg := swank_recv():
        if msg_matches(msg, pattern):
            recv_queue.extend(reversed(nonmatched_msgs))
            return msg
        else:
            nonmatched_msgs.append(msg)


def swank_send(response):
    encoded = sexpdata.dumps(response).encode()
    connection.sendall(f"{len(encoded):06x}".encode())
    connection.sendall(encoded)


def swank_write_string(string, target=Symbol(':repl-result'), thread=None):
    swank_send([Symbol(':write-string'), string, target, thread])


def pydict():
    """Return the __dict__ of attributes for the current module."""
    return sys.modules[module].__dict__


@dataclass
class Abort(Exception):
    msg: str

    def __to_lisp_as__(self):
        return self.msg


class NoResponse(Exception):
    pass


def _pp(object):
    """Print a single object as a presentation."""
    presentation_id = len(presentations)
    presentations.append(object)
    swank_send([Symbol(':presentation-start'),
                presentation_id,
                Symbol(':repl-result')])
    swank_write_string(repr(object))
    swank_send([Symbol(':presentation-end'),
                presentation_id,
                Symbol(':repl-result')])


def pp(*args):
    """Prints args as presentations to emacs repl. If multiple args are given
    the first is printed as a descriptive label."""

    args = list(args)
    if len(args) > 1:
        swank_write_string(args.pop(0) + ': ')

    for i, object in enumerate(args):
        if i > 0:
            swank_write_string(', ')
        _pp(object)

    swank_write_string('\n')


def get_repl_source(filename):
    if m := re.fullmatch(r"<repl source #(\d+)>", filename):
        return repl_source[int(m[1])]


def python_eval(string):
    last_expr, result, io_output = None, None, ""

    string = re.sub(r"#.\(swank:lookup-presented-object-or-lose (\d+).\)",
                    r"__swank_presentations__[\1]",
                    string)
    pyvars = pydict()
    pyvars['__swank_presentations__'] = presentations

    logging.info("evaling: %s", string)

    try:
        filename = f"<repl source #{len(repl_source)}>"
        repl_source.append(string)

        parsed = ast.parse(string, filename)
        if parsed.body and isinstance(parsed.body[-1], ast.Expr):
            last_expr = parsed.body.pop()
        with io.StringIO() as out, contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            exec(compile(parsed, filename, 'exec'), pyvars)
            if last_expr:
                result = eval(compile(ast.Expression(last_expr.value), filename, 'eval'), pyvars)
            io_output = out.getvalue()
    except Exception as e:
        debugger.exception = e
        debugger.frames = [frame for frame, _lineno in traceback.walk_tb(e.__traceback__)]
        debugger.frames.reverse()
        debugger.pending_continuations.append(swank_common.id)
        swank_send([Symbol(':debug'), current_thread_id(), debugger.level,
                    *debugger_info_for_emacs(0, initial_frame_count)])
        swank_send([Symbol(':debug-activate'), current_thread_id(), debugger.level, None])
        server.handle_msg(swank_recv())
        raise NoResponse()

    if io_output:
        swank_write_string(io_output, None, current_thread_id())
        wait_for_event([Symbol(':write-done'), current_thread_id()])

    return result
