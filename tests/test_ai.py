import functools
import inspect

import pytest

import swanky_python.views  # noqa: F401  registers the built-in views
from swanky_python import SwankImage, ai, view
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


@pytest.mark.parametrize("source, shown", [
    ("x = 1\n1 / 0", "x = 1\n⟪ERROR_START⟫1 / 0⟪ERROR_END⟫"),
    ("x = 1\ndef f(a):\n    return a / 0\nf(1)",
     "def f(a):\n    return ⟪ERROR_START⟫a / 0⟪ERROR_END⟫")])
def test_frame_source_of_repl_input(source, shown):
    with pytest.raises(ZeroDivisionError) as e:
        python_eval(source, {"__name__": "__main__"}, save_result=False)
    frame = e.traceback[-1].frame.raw
    for _ in range(2):  # the markers aren't left in linecache
        assert ai.frame_source(frame).split("\n", 1)[1] == shown + "\n```\n"


def test_object_source_unwraps():
    @functools.wraps(len)
    def wrapper(x):
        return len(x)
    assert object_source(wrapper, "wrapper").startswith("wrapper (no source file)")


def test_object_context_of_module():
    context, _ = ai._object_context(ai)
    assert f"Source:\nRead file {ai.__file__}, lines 1-" in context


class Pictures:
    def __init__(self, *images):
        self.images = images

    @view("Pictures", depth=-100)
    def pictures_view(self):
        yield "Pictures:\n"
        yield from self.images
        yield "count", len(self.images)


def test_default_view_with_images():
    png, svg, jpeg = (SwankImage("png", b"1", "plot"), SwankImage("svg", b"2", "drawing"),
                      SwankImage("jpeg", b"3", "photo"))
    text, images = ai._default_view(Pictures(png, svg, jpeg))
    assert text.startswith("Pictures:\n[attachment-1: plot]"
                           "[svg image: drawing, not attached][attachment-2: photo]")
    assert "count = 3" in text
    assert images == [png.data, jpeg.data]


def test_default_view_limits_images():
    png = SwankImage("png", b"1", "plot")
    text, images = ai._default_view(Pictures(*[png] * (ai.MAX_IMAGES + 1)))
    assert len(images) == ai.MAX_IMAGES
    assert text.count("[png image: plot, not attached]") == 1
