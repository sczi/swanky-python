"""Built-in inspector views."""

from collections.abc import Mapping, Sequence, Set
from contextlib import suppress
from datetime import datetime
from inspect import (getdoc, getmembers, getmembers_static, isbuiltin,
                     ismethod, ismethodwrapper, isroutine)

from .inspector import view
from .swank_common import SwankImage, format_type, get_result_image, isdunder


def parents(type):
    return [parent for parent in type.__mro__[1:] if parent != object]


@view(object, "Image", depth=-90, forward="Image")
def image_view(obj):
    """Forward to the image of obj, so it is only rendered once."""
    with suppress(Exception):  # hide the view if rendering fails
        return get_result_image(obj)


@view(SwankImage, "Image", depth=-90)
def swank_image_view(image):
    yield image


@view(int, "Number")
def number_view(n):
    yield f"Value = {n:,} = {n:#_x} = {n:#_o} = {n:#_b}\n"
    if 0 <= n <= 0x10FFFF:
        yield "chr()", chr(n)
    yield "bit_length()", n.bit_length()
    with suppress(OverflowError, ValueError, OSError):
        yield "Unix time", datetime.fromtimestamp(n), True


@view(Mapping, "Items")
def items_view(mapping):
    for key, value in mapping.items():
        yield repr(key), value


@view(Sequence, "Elements")
def sequence_view(seq):
    yield from enumerate(seq)


@view(Set, "Elements")
def set_view(s):
    for value in s:
        yield '', value


RAW_OPTIONS = {"p": "private (starts with _)",
               "d": "dunder (starts with __)",
               "D": "doc strings",
               "m": "user-defined methods",
               "b": "built-in methods",
               "w": "method-wrapper methods",
               "a": "show all"}


@view(object, "Raw", depth=90, options=RAW_OPTIONS)
def raw_view(obj, options):
    """The attributes of obj."""
    if 'a' in options:
        options = options | set("pdmbw")

    if obj_parents := parents(type(obj)):
        yield f"parents: {', '.join(map(format_type, obj_parents))}\n"

    if 'D' in options and (doc := getdoc(obj)):
        yield doc + '\n\n'

    def filter_members(attr):
        return (('m' in options or not ismethod(attr))
                and ('b' in options or not isbuiltin(attr))
                and ('w' in options or not ismethodwrapper(attr)))

    try:
        attrs = getmembers(obj, filter_members)
    except Exception:
        attrs = getmembers_static(obj, filter_members)

    def isprivate(name):
        return name[0] == '_' and not isdunder(name)

    for name, value in attrs:
        if (('d' not in options and isdunder(name))
                or ('p' not in options and isprivate(name))
                or name == '__doc__'):
            continue
        if 'D' in options and isroutine(value) and (doc := getdoc(value)):
            yield '\n' + doc + '\n'
        suffix = "()" if isroutine(value) else ""
        yield f"{name}{suffix}: {format_type(type(value))}", value


@view(object, "Str", depth=95)
def str_view(obj):
    yield str(obj)


@view(object, "Repr", depth=96)
def repr_view(obj):
    yield repr(obj)
