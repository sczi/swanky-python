from dataclasses import dataclass, field
from datetime import datetime
from inspect import getmembers, isbuiltin, ismethod
from typing import Any, Optional

from sexpdata import Symbol

from . import swank_common

inspector_state, inspector_history = None, []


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

    def __post_init__(self):
        self.parts = [self.object]

    def label_value_line(self, label, value):
        id = len(self.parts)
        self.parts.append(value)
        self.content.extend([f"{label} = ", [Symbol(":value"), str(value), id], "\n"])

    def prepare_title(self):
        if self.is_verbose:
            return str(self.object)
        else:
            return f"type: {type(self.object)}, id: {hex(id(self.object))}"

    def prepare_content(self):
        object = self.object
        if isinstance(object, int):
            self.content = [f"Value = {object:,} = {object:#_x} = {object:#_o} = {object:#_b}\n"]
            if 0 <= object <= 0x10FFFF:
                self.label_value_line("chr()", chr(object))

            self.label_value_line("bit_length()", object.bit_length())

            try:
                self.label_value_line("Unix time", datetime.fromtimestamp(object))
            except OverflowError:
                pass
        elif isinstance(object, dict):
            self.content = []
            for key, value in object.items():
                self.label_value_line(key, value)
        elif isinstance(object, list):
            self.content = []
            for index, value in enumerate(object):
                self.label_value_line(index, value)
        elif self.is_verbose and hasattr(object, '__swank_inspect__'):
            object.__swank_inspect__(self)
        else:
            self.content = [f"type: {format_type(type(object))}\n"]

            obj_parents = parents(type(object))
            if self.is_verbose and obj_parents:
                self.content.append(f"parents: {', '.join(map(format_type, obj_parents))}\n")

            self.content.append('\n')

            attrs = getmembers(object, lambda attr: not (ismethod(attr) or isbuiltin(attr)))
            attrs = filter(lambda attr: not attr[0].startswith('__'), attrs)
            if not self.is_verbose:
                attrs = filter(lambda attr: not attr[0].startswith('_'), attrs)

            for attr in attrs:
                self.label_value_line(f"{attr[0]}: {format_type(type(attr[1]))}", attr[1])

    def prepare_range(self, start, end):
        parts = self.content[start:end]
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
    inspector_state = InspectorState(
        object, prev.is_verbose if prev else True, previous=prev
    )

    if object not in inspector_history:
        inspector_history.append(object)

    if inspector_state.previous:
        inspector_state.previous.next = inspector_state

    return inspector_state.to_elisp()


def format_type(type):
    module = type.__module__
    if module == 'builtins' or module == swank_common.module:
        return type.__qualname__
    else:
        return module + '.' + type.__qualname__


def parents(type):
    return [parent for parent in type.__mro__[1:] if parent != object]
