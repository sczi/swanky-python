import io
from dataclasses import dataclass
from typing import Generic, TypeVar

from sexpdata import Symbol
from swanky_python.swank_common import format_type, request
from swanky_python.swank_help import (_class_symbol, _get_class_slots,
                                      _get_instance_slots, get_type_hints,
                                      read_emacs_package_info,
                                      read_emacs_symbol_info)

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
