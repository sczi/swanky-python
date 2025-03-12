import operator
import sys
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any

import sexpdata
from sexpdata import Symbol

presentations: list[Any] = []

swank_environment: dict[Symbol, Any] = {}
swank_macros: set[Symbol] = set()

connection, module, id = None, None, None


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
    swank_write_string(str(object))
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
