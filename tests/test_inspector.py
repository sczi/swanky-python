from swanky_python.inspector import inspect_object, reset_inspector
from swanky_python.swank import init_inspector
from swanky_python.swank_common import request


request.module = "__main__"


class _AmbiguousBool:
    def __bool__(self):
        raise ValueError("ambiguous truth value")


class AmbiguousEq:
    def __eq__(self, _other):
        return _AmbiguousBool()


def test_inspect_object_handles_ambiguous_eq():
    reset_inspector()
    result = inspect_object(AmbiguousEq())
    assert isinstance(result, dict)
    assert "title" in result


def test_init_inspector_with_definition():
    reset_inspector()
    result = init_inspector(None, "swanky_python.inspector.inspect_object")
    assert "inspect_object" in result["title"]
