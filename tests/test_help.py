import io
import sys
from collections import Counter, OrderedDict, deque
from dataclasses import dataclass
from functools import cached_property, partial
from types import ModuleType
from typing import Generic, TypeVar

import pytest
from sexpdata import Symbol
from swanky_python import swank_common
from swanky_python.swank_common import Cons, format_type, request
from swanky_python.swank_help import (_class_symbol, _get_class_slots,
                                      _get_instance_slots, get_type_hints,
                                      help_full_name, help_name,
                                      read_emacs_package_info,
                                      read_emacs_symbol_info,
                                      resolve_doc_reference)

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


def get(alist, key):
    return {cons.car: cons.cdr for cons in alist}[Symbol(':' + key)]


def names(alists):
    return {get(alist, 'name') for alist in alists}


def test_private_methods_hidden():
    info = read_emacs_symbol_info('collections.Counter', Symbol(':class'))
    methods = names(get(info, 'methods'))
    assert {'most_common', '__init__'} <= methods
    assert '_keep_positive' not in methods


def test_class_info_of_non_class():
    assert read_emacs_symbol_info('swanky_python.inspector.defslimefun', Symbol(':class')) is None


def test_private_slots_hidden():
    class Plain:
        __slots__ = ('public', '_private')
        shared = 1
        _hidden = 2

    @dataclass
    class Data:
        public: int
        _private: int

    assert names(_get_instance_slots(Plain)) == {'public'}
    assert names(_get_class_slots(Plain)) == {'shared'}
    assert names(_get_instance_slots(Data)) == {'public'}


def test_private_module_names_hidden():
    identifiers = names(get(read_emacs_package_info('collections'), 'external-symbols'))
    assert 'Counter' in identifiers
    assert not any(name.startswith('_') for name in identifiers)


def test_module_not_in_sys_modules():
    assert 'sys.monitoring' not in sys.modules
    info = read_emacs_package_info('sys.monitoring')
    assert {'get_tool', 'events'} <= names(get(info, 'external-symbols'))


@pytest.mark.parametrize('name, package', [('sys.monitoring.events', 'sys.monitoring'),
                                           ('sys.monitoring.events.CALL', 'sys.monitoring'),
                                           ('sys.maxsize', 'sys')])
def test_variable_package(name, package):
    assert read_emacs_symbol_info(name) == [[Cons(Symbol(':type'), Symbol(':variable'))]]
    assert get(read_emacs_symbol_info(name, Symbol(':variable')), 'package') == package


def test_function_args_without_signature(monkeypatch):
    """Functions inspect finds no signature for still get args, so their help page renders."""
    def unknown():
        pass
    unknown.__signature__ = 1   # makes inspect.signature raise TypeError

    module = ModuleType('some_module')
    module.unknown = unknown
    monkeypatch.setitem(sys.modules, 'some_module', module)

    assert get(read_emacs_symbol_info('math.log', Symbol(':function')), 'args') == '(x, [base=math.e])'
    assert get(read_emacs_symbol_info('some_module.unknown', Symbol(':function')), 'args') == '(...)'


def test_partial(monkeypatch):
    def fetch(url, timeout=10):
        """Fetch url."""

    module = ModuleType('some_module')
    module.quick = partial(fetch, timeout=1)
    module.documented = partial(fetch, timeout=1)
    module.documented.__doc__ = "Fetch url quickly."
    monkeypatch.setitem(sys.modules, 'some_module', module)

    assert read_emacs_symbol_info('some_module.quick') == [[Cons(Symbol(':type'),
                                                                 Symbol(':function'))]]
    info = read_emacs_symbol_info('some_module.quick', Symbol(':function'))
    assert get(info, 'args') == '(url, *, timeout=1)'
    assert get(info, 'documentation') == "Fetch url."

    symbols = get(read_emacs_package_info('some_module'), 'external-symbols')
    assert {get(symbol, 'name'): get(symbol, 'documentation') for symbol in symbols} == {
        'quick': "Fetch url.", 'documented': "Fetch url quickly."}


@pytest.mark.parametrize('obj, name', [
    (sys.monitoring, 'sys.monitoring'),
    (Counter, 'collections.Counter'),
    (int, 'builtins.int'),
    (len, 'builtins.len'),
    (sys.monitoring.get_tool, 'sys.monitoring.get_tool'),
    (Counter().most_common, 'collections.Counter.most_common'),
    ([].append, 'builtins.list.append'),
    (deque().append, 'collections.deque.append'),
    (OrderedDict.move_to_end, 'collections.OrderedDict.move_to_end'),
    (Counter(), 'collections.Counter'),
    (3, 'int'),
    (partial(len), 'functools.partial'),
    (cached_property(len), 'functools.cached_property'),
    (lambda: None, 'function'),
    (ModuleType('unreachable'), 'module'),
    (ModuleType('sys'), 'module')])
def test_help_name(obj, name):
    assert help_name(obj) == name


@pytest.mark.parametrize('symbol, full_name', [
    ('list', 'list'),
    ('builtins.list', 'list'),
    ('collections.Counter', 'collections.Counter'),
    ('sys.monitoring', 'sys.monitoring'),
    ('list.append', 'list.append'),
    ('sys.maxsize', 'sys.maxsize'),
    ('some_module.anonymous', 'some_module.anonymous')])
def test_help_full_name(monkeypatch, symbol, full_name):
    """Modules, classes and functions get their canonical name, other objects
    keep theirs, like a variable or a function that can't be found by its name."""
    module = ModuleType('some_module')
    module.anonymous = lambda: None
    monkeypatch.setitem(sys.modules, 'some_module', module)
    assert help_full_name(symbol) == full_name


def test_help_full_name_of_local(monkeypatch):
    """Locals jedi infers get the name of their type, others None."""
    source = "def f(unknown):\n    xs = []\n    xs, unknown\n"
    monkeypatch.setattr(swank_common, 'emacs_buffer',
                        lambda: (source.rindex(name), source, '/nonexistent/source.py'))
    name = 'xs'
    assert help_full_name(name) == 'list'
    name = 'unknown'
    assert help_full_name(name) is None


def test_help_full_name_shadowed_builtin(monkeypatch):
    """A builtin stays qualified when the current module has its own of that name."""
    monkeypatch.setattr(sys.modules[request.module], 'list', 'shadow', raising=False)
    assert help_full_name('builtins.list') == 'builtins.list'


def test_help_full_name_current_module(monkeypatch):
    """Classes of the current module are unqualified, unless a module shadows them."""
    class Local:
        pass
    Local.__module__, Local.__qualname__ = request.module, 'Local'
    monkeypatch.setattr(sys.modules[request.module], 'Local', Local, raising=False)
    assert help_full_name('Local') == 'Local'
    assert help_full_name(request.module + '.Local') == 'Local'

    monkeypatch.setitem(sys.modules, 'Local', ModuleType('Local'))
    assert help_full_name(request.module + '.Local') == request.module + '.Local'


@pytest.mark.parametrize('target, context, full_name', [
    ('collections.Counter', None, 'collections.Counter'),
    ('Path', 'pathlib.PurePath', 'pathlib.Path'),
    ('most_common', 'collections.Counter', 'collections.Counter.most_common'),
    ('PurePath.with_name', 'pathlib.Path.open', 'pathlib.PurePath.with_name'),
    ('.open', 'pathlib.Path', 'pathlib.Path.open'),
    ('~os.path.join', 'pathlib', 'os.path.join'),
    ('len()', 'pathlib', 'builtins.len'),
    ('sys.monitoring', None, 'sys.monitoring'),
    ('no_such_name', 'pathlib', None),
    ('x', 'no.such.context', None),
    ('.no_such_name', 'pathlib', None)])
def test_resolve_doc_reference(target, context, full_name):
    assert resolve_doc_reference(target, context) == full_name


class CrossReferenced:
    pass


def test_resolve_doc_reference_searches_loaded_modules():
    assert resolve_doc_reference('.CrossReferenced', 'collections') == __name__ + '.CrossReferenced'


def test_resolve_doc_reference_searches_defining_module():
    # JSONDecoder is defined in json.decoder, which json doesn't export scanstring from
    assert resolve_doc_reference('scanstring', 'json.JSONDecoder') == 'json.decoder.scanstring'
