import functools
import inspect

from swanky_python import ai, swank_common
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


def test_object_source_of_reevaluated_module_function():
    """Functions reevaluated from a repl snippet are found in their module's file."""
    snippet = "def safe_signature(obj):\n    pass"
    filename = f"<repl source #{len(swank_common.repl_source)}>"
    swank_common.repl_source.append(snippet)
    globals = {"__name__": swank_common.__name__}
    exec(compile(snippet, filename, "exec"), globals)
    reloaded = globals["safe_signature"]
    first = inspect.getsourcelines(swank_common.safe_signature)[1]
    assert object_source(reloaded, "safe_signature").startswith(
        f"Read file {swank_common.__file__}, lines {first}-")


def test_object_source_unwraps():
    @functools.wraps(len)
    def wrapper(x):
        return len(x)
    assert object_source(wrapper, "wrapper").startswith("wrapper (no source file)")
