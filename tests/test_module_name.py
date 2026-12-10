import os
import sys

import pytest

import swanky_python.swank
from swanky_python.swank_common import Abort, filename_to_module_name, request


@pytest.fixture
def pkg_tree(tmp_path, monkeypatch):
    """tmp_path/root/topkg/sub/mod.py, with root on sys.path."""
    root = tmp_path / 'root'
    sub = root / 'topkg' / 'sub'
    sub.mkdir(parents=True)
    (root / 'topkg' / '__init__.py').write_text('')
    (sub / '__init__.py').write_text('')
    (sub / 'mod.py').write_text('from . import other\n')
    (sub / 'other.py').write_text('')
    monkeypatch.syspath_prepend(str(root))
    yield root
    for name in list(sys.modules):
        if name == 'topkg' or name.startswith('topkg.') or name in ('mod', 'sub'):
            del sys.modules[name]


def test_loaded_module_with_cwd_inside_package(monkeypatch):
    filename = swanky_python.swank.__file__
    monkeypatch.chdir(os.path.dirname(filename))
    monkeypatch.setattr(sys, 'path', ['', *sys.path])
    assert filename_to_module_name(filename) == 'swanky_python.swank'


def test_unloaded_module_with_cwd_inside_package(pkg_tree, monkeypatch):
    sub = pkg_tree / 'topkg' / 'sub'
    monkeypatch.chdir(sub)
    monkeypatch.setattr(sys, 'path', ['', *sys.path])
    assert filename_to_module_name(str(sub / 'mod.py')) == 'topkg.sub.mod'


def test_package_init(pkg_tree):
    init = pkg_tree / 'topkg' / '__init__.py'
    assert filename_to_module_name(str(init)) == 'topkg'


def test_prefers_loaded_top_level_over_namespace_package(tmp_path, monkeypatch):
    """With both tmp and tmp/src on sys.path, src/ is importable as a namespace
    package; prefer pkg.mod (pkg already loaded) over src.pkg.mod."""
    pkg = tmp_path / 'src' / 'nspkg_test'
    pkg.mkdir(parents=True)
    (pkg / '__init__.py').write_text('')
    target = pkg / 'mod.py'
    target.write_text('')
    monkeypatch.setattr(sys, 'path', [str(tmp_path), str(tmp_path / 'src'), *sys.path])
    __import__('nspkg_test')
    try:
        assert filename_to_module_name(str(target)) == 'nspkg_test.mod'
    finally:
        for name in list(sys.modules):
            if name.split('.')[0] in ('nspkg_test', 'src'):
                del sys.modules[name]


def test_sys_path_matches_whole_directories(tmp_path, monkeypatch):
    (tmp_path / 'src').mkdir()
    (tmp_path / 'srcfoo').mkdir()
    target = tmp_path / 'srcfoo' / 'x.py'
    target.write_text('')
    monkeypatch.setattr(sys, 'path', [str(tmp_path / 'src')])
    monkeypatch.setattr('swanky_python.rpc.y_or_n_p', lambda _prompt: False)
    with pytest.raises(Abort):
        filename_to_module_name(str(target))


def test_abort_explains_invalid_identifier(tmp_path, monkeypatch):
    target = tmp_path / 'demo-buggy.py'
    target.write_text('')
    monkeypatch.setattr(sys, 'path', [str(tmp_path)])
    with pytest.raises(Abort, match="'demo-buggy' isn't a valid Python identifier; "
                                    "rename it to demo_buggy.py"):
        filename_to_module_name(str(target), ask=False)


def test_abort_explains_not_on_sys_path(tmp_path, monkeypatch):
    target = tmp_path / 'x.py'
    target.write_text('')
    monkeypatch.setattr(sys, 'path', [])
    with pytest.raises(Abort, match="isn't on sys.path"):
        filename_to_module_name(str(target), ask=False)


def test_abort_explains_module_loaded_elsewhere(tmp_path, monkeypatch):
    """Editing a package's source while a non-editable install of it is loaded."""
    for copy in ('installed', 'source'):
        (tmp_path / copy / 'elsewhere_pkg').mkdir(parents=True)
        (tmp_path / copy / 'elsewhere_pkg' / '__init__.py').write_text('')
        (tmp_path / copy / 'elsewhere_pkg' / 'mod.py').write_text('')
    monkeypatch.setattr(sys, 'path', [str(tmp_path / 'installed'), *sys.path])
    __import__('elsewhere_pkg.mod')
    try:
        with pytest.raises(Abort, match="elsewhere_pkg.mod is loaded from .*installed"):
            filename_to_module_name(str(tmp_path / 'source' / 'elsewhere_pkg' / 'mod.py'),
                                    ask=False)
    finally:
        for name in ('elsewhere_pkg', 'elsewhere_pkg.mod'):
            sys.modules.pop(name, None)


def test_abort_explains_shadowed_module(tmp_path, monkeypatch):
    target = tmp_path / 'json.py'
    target.write_text('')
    monkeypatch.setattr(sys, 'path', [*sys.path, str(tmp_path)])
    with pytest.raises(Abort, match="import json loads .* instead"):
        filename_to_module_name(str(target), ask=False)


def test_load_file_with_filename_as_module(pkg_tree, monkeypatch):
    """slime-compile-and-load-file sends the filename as the module: import
    the module once if new, otherwise re-evaluate it in its namespace."""
    target = pkg_tree / 'topkg' / 'counter.py'
    target.write_text('count = globals().get("count", 0) + 1\n')
    for expected in (1, 2):
        monkeypatch.setattr(request, 'module', str(target), raising=False)
        swanky_python.swank.load_file(str(target))
        assert sys.modules['topkg.counter'].count == expected
