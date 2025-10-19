import io

from swanky_python.swank_help import get_type_hints


def test_typeshed():
    hints = get_type_hints(io.TextIOWrapper)
    assert hints['readlines']
