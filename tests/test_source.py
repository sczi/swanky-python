"""Finding the current source of code compiled from an older version of its file."""
import sys
from types import ModuleType, SimpleNamespace

import pytest

from swanky_python import ai
from swanky_python.swank import eval_region, load_file
from swanky_python.swank_common import (cache_source, emacs_position, find_source,
                                        lines_moved, source_location)

SHORT = "def f():\n    return 1\n"
LONG = "def f():\n    a = 1\n    b = 2\n    c = 3\n    return a\n"
G = "def g(n):\n    doubled = n * 2\n    return doubled / 0\n"
M = "    def m(self):\n        return 1\n"
C = "@(lambda cls: cls)\nclass C:\n" + M


@pytest.fixture(params=[(SHORT, LONG), (LONG, SHORT)], ids=['longer', 'shorter'])
def edited(request, monkeypatch, tmp_path):
    """A module and its source, after editing and evaling only its first function."""
    before, after = request.param
    rest = f"\n\n{G}\n\n{C}"
    file = tmp_path / "moved_mod.py"
    file.write_text(before + rest)
    module = ModuleType(file.stem)
    module.__file__ = str(file)
    monkeypatch.setitem(sys.modules, module.__name__, module)
    monkeypatch.setattr('swanky_python.swank_common.request.module', module.__name__, raising=False)
    load_file(str(file))
    file.write_text(after + rest)
    eval_region(after, str(file), 1)
    return module, after + rest


def test_source_after_evaling_edited_function(edited):
    module, text = edited
    for obj, source in [(module.g, G), (module.C, C), (module.C.m, M), (module.C().m, M),
                        (module, text)]:
        _, lines, first, last = find_source(obj)
        assert ''.join(lines[first - 1:last]) == source
        position = source_location(obj)[2]['position']
        assert text[position - 1:].startswith(source)
        assert f"lines {first}-{last}\n{first}: {source.splitlines()[0]}" in ai.object_source(obj, "")


def test_frame_source_after_evaling_edited_function(edited):
    module, text = edited
    with pytest.raises(ZeroDivisionError) as e:
        module.g(1)
    header, source = ai.frame_source(e.traceback[-1].frame.raw).split("\n", 1)
    line = text[:text.index("return doubled")].count("\n") + 1
    assert header.endswith(f'start_line="{line}"')
    assert source == G.replace("doubled / 0", "⟪ERROR_START⟫doubled / 0⟪ERROR_END⟫") + "```\n"


def test_lines_moved_is_zero_if_unknown():
    def moved(source, obj=compile("def f(): pass", "f.py", 'exec').co_consts[0]):
        return lines_moved(obj, source.splitlines(keepends=True))

    assert moved("\n\ndef f(): pass") == 2
    assert moved("\ndef f(): pass\ndef f(): pass") == 0
    assert moved("\ndef g(): pass") == 0
    assert moved("\ndef f(:") == 0
    pydumpling_code = SimpleNamespace(co_name='f', co_firstlineno=1)
    assert moved("\ndef f(): pass", SimpleNamespace(f_code=pydumpling_code)) == 0


@pytest.mark.parametrize('newline', ["\n", "\r\n"])
def test_position_is_in_bytes(tmp_path, newline):
    file = tmp_path / "bytes.py"
    content = newline.join(["# é", "é = 1; target = 2", ""]).encode()
    file.write_bytes(content)
    assert emacs_position(file, 2, col=7) == content.index(b"target") + 1


def test_position_in_file_first_saved_after_eval(tmp_path):
    file = tmp_path / "new.py"
    cache_source(str(file), "x = 1\ny = 2\n")
    assert emacs_position(str(file), 2) == 7
    file.write_text("long_name = 1\ny = 2\n")
    assert emacs_position(file, 2) == 15
