import io
from typing import Generic, TypeVar

from swanky_python.swank_help import get_type_hints

T = TypeVar('T')


def test_typeshed():
    hints = get_type_hints(io.TextIOWrapper)
    assert hints['readlines']


def test_typeshed_skips_names_without_child_nodes():
    class Box(Generic[T]):
        pass

    get_type_hints(Box)
