import io
from typing import Generic, TypeVar

from sexpdata import Symbol
from swanky_python.swank_common import format_type, request
from swanky_python.swank_help import get_type_hints
from swanky_python.swank_help import _class_symbol

T = TypeVar('T')

request.module = "__main__"


class WeirdMeta(type):
    @property
    def __module__(cls):
        return "synthetic"


def test_typeshed():
    hints = get_type_hints(io.TextIOWrapper)
    assert hints['readlines']


def test_typeshed_skips_names_without_child_nodes():
    class Box(Generic[T]):
        pass

    get_type_hints(Box)


def test_class_symbol_handles_non_string_module():
    assert _class_symbol(WeirdMeta) == Symbol(f"{__name__}.WeirdMeta")


def test_format_type_handles_non_string_module():
    assert format_type(WeirdMeta) == f"{__name__}.WeirdMeta"
