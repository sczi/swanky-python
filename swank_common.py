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


def swank_recv():
    if length := connection.recv(6):
        length = int(length.decode(), 16)
        msg = connection.recv(length).decode()
        return sexpdata.loads(msg)


def swank_send(response):
    encoded = sexpdata.dumps(response).encode()
    connection.sendall(f"{len(encoded):06x}".encode())
    connection.sendall(encoded)


def pydict():
    """Return the __dict__ of attributes for the current module."""
    return sys.modules[module].__dict__


@dataclass
class Abort(Exception):
    msg: str

    def __to_lisp_as__(self):
        return self.msg
