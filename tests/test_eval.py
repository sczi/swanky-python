import importlib.util
import inspect
import linecache
import sys
from collections import namedtuple
from types import ModuleType

import pytest

from swanky_python.swank import (eval_and_grab_output, eval_region,
                                 eval_regions, load_file)
from swanky_python.swank_common import (emacs_location, get_last_result,
                                        python_eval, recent_evals, request,
                                        source_location)

request.module = "__main__"


def test_assignment_result():
    assert 4 == python_eval("n = 2 + 2")


def test_result_after_future_import():
    assert 4 == python_eval("from __future__ import annotations\n2 + 2")


def test_recent_evals():
    python_eval("1 + 1")
    python_eval("2 + 2", save_result=False)  # as for evals by an LLM
    python_eval("_\n")
    assert recent_evals[-1] == "1 + 1"


def test_recent_evals_skips_loaded_files(tmp_path, monkeypatch):
    file = tmp_path / "recent_evals_mod.py"
    file.write_text("loaded = True\n")
    module = ModuleType("recent_evals_mod")
    module.__file__ = str(file)
    monkeypatch.setitem(sys.modules, module.__name__, module)
    monkeypatch.setattr(request, "module", "__main__")  # load_file changes it
    python_eval("1 + 1")
    load_file(str(file))
    assert module.loaded
    assert recent_evals[-1] == "1 + 1"


def test_ai_edits_are_not_saved(monkeypatch):
    python_eval("1 + 1")
    monkeypatch.setattr(request, "is_ai_request", True)
    assert eval_region("ai_edited = 5") == "=> 5"
    assert recent_evals[-1] == "1 + 1"
    assert get_last_result() == 2


f_locals = None
x = 9


def f():
    global f_locals
    x = 7
    f_locals = locals()


def test_eval_with_locals():
    f()
    assert 9 == python_eval("x", globals=globals())
    assert 7 == python_eval("x", globals=globals(), locals=f_locals)


def test_eval_and_grab_output():
    assert ["hello\n", "42"] == eval_and_grab_output("print('hello')\n21 * 2")


def test_eval_with_first_line():
    globals = {"__name__": "__test_first_line__"}
    python_eval("def g():\n    1 / 0", globals, filename="g.py", first_line=10)
    code = globals["g"].__code__
    assert (code.co_filename, code.co_firstlineno) == ("g.py", 10)
    with pytest.raises(ZeroDivisionError) as e:
        globals["g"]()
    assert e.tb.tb_next.tb_lineno == 11


def test_syntax_error_with_first_line():
    with pytest.raises(SyntaxError) as e:
        python_eval("x = (", filename="h.py", first_line=5)
    assert (e.value.filename, e.value.lineno) == ("h.py", 5)


def test_eval_region_in_file(tmp_path):
    file = tmp_path / "mod.py"
    file.write_text("if True:\n    def region_fn():\n        return 1\n")
    eval_region("    def region_fn():\n        return 1\n", str(file), 2)
    code = python_eval("region_fn").__code__
    assert (code.co_filename, code.co_firstlineno) == (str(file), 2)


def test_eval_regions(tmp_path):
    file = str(tmp_path / "mod.py")
    regions = [["REGION_X = 1", 1], ["def regions_fn(x=REGION_X):\n    return x", 4]]
    eval_regions(regions, file)
    assert python_eval("regions_fn()") == 1
    code = python_eval("regions_fn").__code__
    assert (code.co_filename, code.co_firstlineno) == (file, 4)


def test_eval_regions_stops_at_error(tmp_path):
    with pytest.raises(ZeroDivisionError):
        eval_regions([["1 / 0", 1], ["after_error = 1", 2]], str(tmp_path / "mod.py"))
    with pytest.raises(NameError):
        python_eval("after_error")


def test_eval_region_without_file():
    eval_region("def repl_fn():\n    return 1\n", None, 7)
    code = python_eval("repl_fn").__code__
    assert code.co_filename.startswith("<repl source #")
    assert code.co_firstlineno == 1


# inspect.getsourcefile only finds the repl source of functions in an imported module
@pytest.mark.parametrize("module", ["__main__", "__not_in_sys_modules__"])
def test_source_location_of_evaled_function(module):
    globals = {"__name__": module}
    source = "x = 1\ndef evaled_fn():\n    return x\n"
    python_eval(source, globals)
    fn = globals["evaled_fn"]
    location = source_location(fn)
    assert location == emacs_location(fn.__code__.co_filename, 2)
    assert location[1:3] == [{"source-form": source}, {"position": source.index("def") + 1}]


def test_source_location_without_source():
    extension = ModuleType("extension")
    extension.__file__ = "/nonexistent/extension.so"
    extension.__spec__ = importlib.util.spec_from_file_location("extension", extension.__file__)
    assert source_location(extension) is None
    assert source_location(len) is None
    assert source_location(namedtuple("Point", "x y")) is None
    frame = python_eval("import sys\n(lambda: sys._getframe())()", {"__name__": "__main__"})
    assert source_location(frame) is None
    assert source_location(frame.f_code) is None


def test_eval_region_with_unsaved_buffer(tmp_path):
    file = tmp_path / "mod.py"
    file.write_text("def unsaved_fn():\n    return 1\n")
    buffer = "# new\ndef unsaved_fn():\n    return 2\n"
    eval_region("def unsaved_fn():\n    return 2\n", str(file), 2, None, buffer)
    fn = python_eval("unsaved_fn")
    assert inspect.getsourcelines(fn) == (["def unsaved_fn():\n", "    return 2\n"], 2)
    file.write_text(buffer + "\n")  # saving changes the file's size, so it's reread
    linecache.checkcache(str(file))
    assert linecache.getlines(str(file)) == (buffer + "\n").splitlines(keepends=True)
