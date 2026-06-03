from collections.abc import Mapping, Sequence, Sized
from contextlib import suppress
from dataclasses import dataclass, field
from datetime import datetime
from inspect import (getdoc, getmembers, getmembers_static, isbuiltin,
                     ismethod, ismethodwrapper, ismodule, isroutine)
from typing import Any, Optional

from sexpdata import Symbol

from . import rpc
from .swank_common import (Vector, defslimefun, format_type, get_result_image,
                           isdunder, pydict, repr, safe_str, type_name)

inspector_state, inspector_history, history_ids = None, [], set()

INSPECT_GLOBALS = 'inspect-globals-0cad24d1-26f7-4959-9552-1d56a0f875f5'


def is_inspect_globals(value):
    return type(value) is str and value == INSPECT_GLOBALS


@dataclass
class InspectorState:
    object: Any
    is_verbose: bool
    previous: Optional["InspectorState"] = None
    next: Optional["InspectorState"] = None
    parts: list[Any] = field(default_factory=list)
    actions: list[Any] = field(default_factory=list)
    metadata: dict[Any, Any] = field(default_factory=dict)
    content: list[Any] = field(default_factory=list)
    options: set[str] = field(default_factory=set)
    autorefresh: bool = False

    def __post_init__(self):
        if is_inspect_globals(self.object):
            self.autorefresh = True

    def label_value_line(self, label, value, as_string=False):
        id = len(self.parts)

        if id == 1:
            self.content.append('\n')
        self.parts.append(value)
        self.content.extend([f"{label} = " if label != "" else "",
                             [Symbol(":value"), str(value) if as_string else repr(value), id],
                             "\n"])

    def prepare_title(self):
        if is_inspect_globals(self.object):
            return "Global Variables"
        elif self.is_verbose:
            return safe_str(self.object)
        else:
            return f"type: {type(self.object)}, id: {hex(id(self.object))}"

    def prepare_object(self, obj):
        "Prepare self.content for obj."
        obj_parents = parents(type(obj))
        if self.is_verbose and obj_parents:
            self.content.append(f"parents: {', '.join(map(format_type, obj_parents))}\n")

        if 'D' in self.options:
            if doc := getdoc(self.object):
                self.content.append(doc + '\n\n')

        def filter_members(attr):
            return (('m' in self.options or not ismethod(attr))
                    and ('b' in self.options or not isbuiltin(attr))
                    and ('w' in self.options or not ismethodwrapper(attr)))

        try:
            attrs = getmembers(obj, filter_members)
        except Exception:
            attrs = getmembers_static(obj, filter_members)

        def isprivate(name):
            return name[0] == '_' and not isdunder(name)

        attrs = filter(lambda attr:
                       ('d' in self.options or not isdunder(attr[0]))
                       and ('p' in self.options or not isprivate(attr[0]))
                       and attr[0] != '__doc__',
                       attrs)

        for attr in attrs:
            if 'D' in self.options and isroutine(attr[1]):
                if doc := getdoc(attr[1]):
                    self.content.append('\n' + doc + '\n')

            suffix = "()" if isroutine(attr[1]) else ""
            self.label_value_line(f"{attr[0]}{suffix}: {format_type(type(attr[1]))}", attr[1])

    def prepare_content(self):
        object = self.object
        self.parts = [object]
        self.content = [f"type: {type_name(object)}\n"]
        if isinstance(object, Sized):
            self.content.append(f"len: {len(object)}\n")

        if is_inspect_globals(object):
            self.content = []
            globals, locals = pydict()
            for key, value in globals.items():
                if isdunder(key) or callable(value) \
                   or ismodule(value) or key == '_':
                    continue
                self.label_value_line(key, value)
        elif not self.is_verbose:
            self.prepare_object(object)
        elif image := get_result_image(object):
            self.content.append(Vector("image", 0, 5,
                                       [Symbol("display"),
                                        [Symbol('image'),
                                         Symbol(':type'), Symbol(image['type']),
                                         Symbol(':data'), image['data']]]))
        elif isinstance(object, int):
            self.content.append(f"Value = {object:,} = {object:#_x} = {object:#_o} = {object:#_b}\n")
            if 0 <= object <= 0x10FFFF:
                self.label_value_line("chr()", chr(object))

            self.label_value_line("bit_length()", object.bit_length())

            with suppress(OverflowError, ValueError):
                self.label_value_line("Unix time", datetime.fromtimestamp(object), as_string=True)
        elif isinstance(object, Mapping):
            for key, value in object.items():
                self.label_value_line(key, value)
        elif isinstance(object, Sequence):
            for index, value in enumerate(object):
                self.label_value_line(index, value)
        elif isinstance(object, set):
            for value in object:
                self.label_value_line('', value)
        elif hasattr(object, '__swank_inspect__'):
            object.__swank_inspect__(self)
        else:
            self.prepare_object(object)

    def prepare_range(self, start, end):
        parts = self.content[start:end]

        if end < len(self.content):
            parts.append('\n')

        return [
            parts,
            start + len(parts) if len(parts) < end - start else end + 1000,
            start,
            end,
        ]

    def to_elisp(self):
        self.prepare_content()
        return {
            "title": self.prepare_title(),
            "id": 0,
            "content": self.prepare_range(0, 500),
        }


def reset_inspector():
    global inspector_state, inspector_history
    inspector_state = None
    inspector_history = []


def inspect_object(object):
    global inspector_state
    prev = inspector_state
    if prev:
        inspector_state = InspectorState(object, prev.is_verbose, previous=prev, options=prev.options)
    else:
        inspector_state = InspectorState(object, True, previous=None)

    if id(object) not in history_ids:
        inspector_history.append(object)
        history_ids.add(id(object))

    if inspector_state.previous:
        inspector_state.previous.next = inspector_state

    return inspector_state.to_elisp()


def parents(type):
    return [parent for parent in type.__mro__[1:] if parent != object]


@defslimefun
def set_filter_options(options):
    inspector_state.options = set(options)
    if 'a' in options:
        inspector_state.options |= set("pdmbw")
    return inspector_state.to_elisp()


@defslimefun
def inspectee_type():
    return type_name(inspector_state.object)


def reinspect():
    rpc.inspector_reinspect(inspector_state.to_elisp())
