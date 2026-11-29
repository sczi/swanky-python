import functools
import inspect

from swanky_python import ai
from swanky_python.ai import format_file_lines, object_source
from swanky_python.swank_common import python_eval


def test_format_file_lines():
    assert format_file_lines("f.py", ["a", "b"], 3, 5) == (
        "Read file f.py, lines 3-4\n3: a\n4: b\n"
        "[Output truncated. Continue reading with offset: 5]")
    assert format_file_lines("f.py", ["a"], 1, 1) == "Read file f.py, lines 1-1\n1: a"


def test_object_source_of_decorated_function():
    lines, first = inspect.getsourcelines(ai.autodebug_prompt)
    source = object_source(ai.autodebug_prompt, "autodebug_prompt")
    assert source.startswith(f"Read file {ai.__file__}, lines {first}-")
    assert f"{first}: @defslimefun" in source
    assert f"{first + 1}: def autodebug_prompt():" in source


def test_object_source_without_source_file():
    assert object_source(len, "len") == (
        "len (no source file)\n<built-in function len>\nSignature: (obj, /)")


def test_object_source_of_repl_function():
    globals = {"__name__": "__test_repl__"}
    python_eval("x = 1\ndef f(a):\n    return a\ny = 2", globals, save_result=False)
    source = object_source(globals["f"], "f")
    assert source.startswith("Read file <repl source #")
    assert source.endswith(", lines 2-3\n2: def f(a):\n3:     return a\n"
                           "[Output truncated. Continue reading with offset: 4]")


def test_object_source_of_function_evaluated_from_file(tmp_path):
    """Functions evaluated from part of a file show that file's source."""
    file = tmp_path / "mod.py"
    file.write_text("x = 1\n\ndef f(a):\n    return a\n\ny = 2\n")
    globals = {"__name__": "__test_file__"}
    python_eval("def f(a):\n    return a\n", globals,
                filename=str(file), first_line=3, save_result=False)
    assert object_source(globals["f"], "f") == (
        f"Read file {file}, lines 3-4\n3: def f(a):\n4:     return a\n"
        "[Output truncated. Continue reading with offset: 5]")


def test_object_source_unwraps():
    @functools.wraps(len)
    def wrapper(x):
        return len(x)
    assert object_source(wrapper, "wrapper").startswith("wrapper (no source file)")
