import dataclasses
import importlib.metadata
import inspect
import sys
from collections import defaultdict
from dataclasses import is_dataclass

from packaging.requirements import Requirement
from sexpdata import Symbol

from . import swank_common
from .inspector import isdunder
from .swank_common import defslimefun, dict_to_alist, safe_str

distribution_packages = defaultdict(set)
distributions = {}

for package, dists in importlib.metadata.packages_distributions().items():
    for distribution in dists:
        distribution_packages[distribution].add(package)

for distribution in importlib.metadata.distributions():
    distributions[distribution.name] = distribution


@defslimefun
def read_emacs_systems_info():
    for name in sorted(distributions, key=str.casefold):
        yield read_emacs_system_info(name)


@defslimefun
def read_emacs_system_info(name):
    name = Requirement(name).name
    packages = distribution_packages[name]
    distribution = distributions[name]
    info = {'type': Symbol(':system'),
            'name': name,
            'packages': packages,
            'loaded-p': all(package in sys.modules for package in packages)}
    if summary := distribution.metadata.json['summary']:
        info['documentation'] = summary
    if requires := distribution.requires:
        info['dependencies'] = requires
    return dict_to_alist(info)


def _symbol_type(obj):
    if inspect.isroutine(obj):
        return Symbol(':function')
    elif inspect.isclass(obj):
        return Symbol(':class')
    elif inspect.ismodule(obj):
        return Symbol(':package')
    else:
        return Symbol(':variable')


@defslimefun
def read_emacs_package_info(package):
    module = sys.modules[package]

    return dict_to_alist({'type': Symbol(':package'),
                          'name': package,
                          'documentation': inspect.getdoc(module),
                          'external-symbols': [dict_to_alist({'symbol': Symbol(package + '.' + name),
                                                              'name': name,
                                                              'documentation': inspect.getdoc(obj)
                                                              if _symbol_type(obj) != Symbol(':variable') else None,
                                                              'package': package,
                                                              'type': _symbol_type(obj)})
                                               for name, obj in
                                               inspect.getmembers(module)
                                               if not isdunder(name)]})


def _class_symbol(c):
    return Symbol(c.__module__ + '.' + c.__qualname__)


def _get_slots(cls):
    annotations = inspect.get_annotations(cls)
    if is_dataclass(cls):
        names = [field.name for field in dataclasses.fields(cls)]
    else:
        names = [name for name, _value in
                 inspect.getmembers_static(cls, inspect.isdatadescriptor)
                 if not isdunder(name)]
    return [dict_to_alist({'name': name}
                          | ({'documentation': str(annotations[name])}
                             if name in annotations else {}))
            for name in names]


@defslimefun
def read_emacs_symbol_info(symbol, type=None):
    if '.' in symbol:
        module, symbol = symbol.rsplit('.', maxsplit=1)
    else:
        module = swank_common.module

    try:
        obj = getattr(sys.modules[module], symbol)
    except AttributeError:
        try:
            obj = __builtins__[symbol]
        except KeyError:
            return None
        module = 'builtins'

    if type is None:
        return [dict_to_alist({'type': _symbol_type(obj)})]

    common_properties = {'symbol': Symbol(module + '.' + symbol),
                         'name': symbol,
                         'documentation': inspect.getdoc(obj),
                         'package': module}
    if type == Symbol(':class'):
        return dict_to_alist(common_properties
                             | {'slots': _get_slots(obj),
                                'methods': [dict_to_alist({'name': Symbol(name),
                                                           'documentation': inspect.getdoc(value)})
                                            for name, value in
                                            inspect.getmembers(obj, inspect.isroutine)
                                            if not isdunder(name) or name == '__init__'],
                                'direct-superclasses': [_class_symbol(c) for c in obj.__mro__[1:]],
                                'direct-subclasses': [_class_symbol(c) for c in obj.__subclasses__()]})
    elif type == Symbol(':function'):
        return dict_to_alist(common_properties
                             | {'args': str(inspect.signature(obj))})
    elif type == Symbol(':variable'):
        del common_properties['documentation']
        return dict_to_alist(common_properties
                             | {'boundp': True,
                                'value': safe_str(obj)})
