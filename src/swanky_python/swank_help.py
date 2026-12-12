import ast
import dataclasses
import importlib.metadata
import inspect
import pkgutil
import sys
import typing
from ast import AnnAssign, FunctionDef
from collections import ChainMap, defaultdict
from dataclasses import is_dataclass
from functools import partial
from inspect import isdatadescriptor, isroutine
from pathlib import Path

from packaging.requirements import Requirement
from sexpdata import Symbol
from typeshed_client import get_search_context
from typeshed_client.parser import get_stub_names

from .swank_common import (defslimefun, dict_to_alist, format_type, request,
                           resolve_name, resolve_object_path,
                           resolve_qualified_name, safe_module_name,
                           safe_signature, safe_str, type_name)

distribution_packages = defaultdict(set)
distributions = {}

for package, dists in importlib.metadata.packages_distributions().items():
    for distribution in dists:
        distribution_packages[distribution].add(package)

for distribution in importlib.metadata.distributions():
    distributions[distribution.name] = distribution


@defslimefun('swank')
def list_asdf_systems():
    return distributions.keys()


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


def _getdoc(obj):
    """Docstring of obj, or if it is a partial without its own, of the function it calls."""
    if isinstance(obj, partial) and obj.__doc__ == partial.__doc__:
        obj = obj.func
    return inspect.getdoc(obj)


def _symbol_type(obj):
    if isroutine(obj):
        return Symbol(':function')
    elif inspect.isclass(obj):
        return Symbol(':class')
    elif inspect.ismodule(obj):
        return Symbol(':package')
    else:
        return Symbol(':variable')


def _class_symbol(c):
    if mod := safe_module_name(c):
        return Symbol(mod + '.' + c.__qualname__)
    return Symbol(c.__qualname__)


def get_type_hints(cls):
    """Get type hints from cls or module if available, try typeshed if not."""

    try:
        if annotations := typing.get_type_hints(cls):
            return annotations
    except Exception:
        return inspect.get_annotations(cls)

    def ast_type(name_info):
        a = name_info.ast
        if isinstance(a, AnnAssign):
            return ast.unparse(a.annotation)
        if isinstance(a, FunctionDef):
            if a.returns:
                return ast.unparse(a.returns)

    # without a search_path typeshed_client runs a new python process to get sys.path
    context = get_search_context(search_path=[Path(path) for path in sys.path
                                              if path and isinstance(path, str)])
    all_child_nodes = []
    if inspect.ismodule(cls):
        stubs = get_stub_names(cls.__name__, search_context=context)
        if stubs:
            all_child_nodes.append(stubs)
    else:
        for c in cls.__mro__:
            stubs = get_stub_names(c.__module__, search_context=context)
            if stubs:
                if name_info := stubs.get(c.__qualname__):
                    if name_info.child_nodes:
                        all_child_nodes.append(name_info.child_nodes)

    return {name: ast_type(name_info) for name, name_info in ChainMap(*all_child_nodes).items()
            if ast_type(name_info)}


def _resolve_module(name):
    """Find a module that may only be an attribute of another, like sys.monitoring."""
    return sys.modules[name] if name in sys.modules else pkgutil.resolve_name(name)


@defslimefun
def read_emacs_package_info(package, shallow=False):
    module = _resolve_module(package)

    if shallow:
        external_symbols = {}
    else:
        annotations = get_type_hints(module)

        def _documentation(name, obj):
            if _symbol_type(obj) != Symbol(':variable'):
                return _getdoc(obj)
            else:
                if name in annotations:
                    return format_type(annotations[name])
                else:
                    return type_name(obj)
        external_symbols = {'external-symbols':
                            [dict_to_alist({'symbol': Symbol(package + '.' + name),
                                            'name': name,
                                            'documentation': _documentation(name, obj),
                                            'package': package,
                                            'type': _symbol_type(obj)})
                             for name, obj in
                             inspect.getmembers(module)
                             if not name.startswith('_')]}

    return dict_to_alist({'type': Symbol(':package'),
                          'name': package,
                          'documentation': inspect.getdoc(module)}
                         | external_symbols)


@defslimefun
def read_emacs_packages_info():
    return sorted(read_emacs_package_info(package, True) for package in list(sys.modules.keys()))


def defined_in(name, obj):
    """Return the base class which obj inherits from, where name was originally defined."""
    for parent in obj.__mro__[1:]:
        if name in parent.__dict__:
            return dict_to_alist({'name': parent.__name__,
                                  'symbol': _class_symbol(parent)})


def _get_instance_slots(cls):
    annotations = get_type_hints(cls)
    if is_dataclass(cls):
        names = [field.name for field in dataclasses.fields(cls)]
    else:
        names = [name for name, _value in
                 inspect.getmembers_static(cls, inspect.isdatadescriptor)]
    return [dict_to_alist({'name': name}
                          | ({'documentation': format_type(annotations[name])}
                             if name in annotations else {}))
            for name in names if not name.startswith('_')]


def _get_class_slots(cls):
    annotations = get_type_hints(cls)

    def filter_members(attr):
        return not isroutine(attr) and not isdatadescriptor(attr)

    return [dict_to_alist({'name': name,
                           'defined-in': defined_in(name, cls),
                           'documentation': format_type(annotations[name])
                           if name in annotations else type_name(value)})
            for name, value in inspect.getmembers_static(cls, filter_members)
            if not name.startswith('_')]


def _containing_module(full_name):
    """Name of the innermost module containing full_name."""
    module = full_name.rpartition('.')[0] or full_name
    while not inspect.ismodule(_resolve_module(module)):
        module = module.rpartition('.')[0]
    return module


@defslimefun
def help_name(obj):
    """Name of the help page for obj: its own if it is a module, class or
    function that can be found by name, otherwise that of its type."""
    if inspect.ismodule(obj):
        name = obj.__name__
        if resolve_object_path(name)[0] is obj:
            return name
    elif hasattr(obj, '__qualname__'):
        # builtin methods have no __module__, but their class does
        owner = getattr(obj, '__objclass__', getattr(obj, '__self__', None))
        module = safe_module_name(obj) or safe_module_name(owner) or 'builtins'
        name = module + '.' + obj.__qualname__
        # compare names, as a bound method is not the function found in its class
        if getattr(resolve_object_path(name)[0], '__qualname__', None) == obj.__qualname__:
            return name
    return type_name(obj)


@defslimefun
def help_full_name(symbol):
    """Name of the help page for symbol: the canonical name of the module,
    class or function it refers to, like builtins.list for a local variable
    jedi infers to be a list, otherwise the full name symbol resolves to, so
    looking it up again doesn't need jedi. None if symbol can't be resolved.
    Names in the current module or builtins are unqualified, like list,
    unless that finds another object of the same name."""
    obj, full_name = resolve_name(symbol)
    if obj is None:
        return None
    name = help_name(obj)
    if _symbol_type(obj) == Symbol(':variable') or name == type_name(obj):
        name = full_name
    for prefix in (request.module + '.', 'builtins.'):
        short = name.removeprefix(prefix)
        if short != name and resolve_qualified_name(short)[0] is obj:
            return short
    return name


def _exists(full_name):
    return resolve_object_path(full_name)[0] is not None


def _prefixes(full_name):
    """'a.b.c' -> ['a.b.c.', 'a.b.', 'a.']"""
    parts = full_name.split('.')
    return ['.'.join(parts[:i]) + '.' for i in range(len(parts), 0, -1)]


def _scopes(context):
    """Names to look up cross-references in, from a docstring on the help page
    of context: context and its parents, then the module that defines it."""
    for prefix in ('', request.module + '.', 'builtins.'):
        obj, full_name = resolve_object_path(prefix + context)
        if obj is not None:
            scopes = _prefixes(full_name)
            if module := safe_module_name(obj):
                scopes += [scope for scope in _prefixes(module) if scope not in scopes]
            return scopes
    return []


def _defined_in_loaded_module(name):
    """Full name of name in a loaded module, preferring the one defining it."""
    found = [(module, obj) for module in sorted(sys.modules, key=len)
             if (obj := resolve_object_path(module + '.' + name)[0]) is not None]
    for module, obj in found:
        if safe_module_name(obj) == module:
            return module + '.' + name
    return found[0][0] + '.' + name if found else None


@defslimefun
def resolve_doc_reference(target, context=None):
    """Full name of the object a Sphinx cross-reference like :class:`target`
    refers to, from a docstring on the help page of context. Like Sphinx, look
    in context and its parents, and try target as an absolute name, first if it
    is dotted so os.path.join isn't found as pathlib.os.path.join. A target
    like .name may be found in any loaded module."""
    target = target.lstrip('~').removesuffix('()')
    scopes = _scopes(context) if context else []
    if target.startswith('.'):
        candidates = [scope + target[1:] for scope in scopes]
    elif '.' in target:
        candidates = [target] + [scope + target for scope in scopes]
    else:
        candidates = [scope + target for scope in scopes] + [target, 'builtins.' + target]
    if name := next((name for name in candidates if _exists(name)), None):
        return name
    if target.startswith('.'):
        return _defined_in_loaded_module(target[1:])


@defslimefun
def read_emacs_symbol_info(symbol, kind=None):
    obj, full_name = resolve_name(symbol)
    if obj is None:
        return

    if kind is None:
        return [dict_to_alist({'type': _symbol_type(obj)})]

    module = getattr(obj, '__module__', None) or _containing_module(full_name)

    common_properties = {'symbol': Symbol(full_name),
                         'name': symbol,
                         'documentation': _getdoc(obj),
                         'package': module}
    if kind == Symbol(':class'):
        if not inspect.isclass(obj):
            return
        if type in obj.__mro__:
            subclasses = obj.__subclasses__(obj)
        else:
            subclasses = obj.__subclasses__()

        return dict_to_alist(common_properties
                             | {'instance-slots': _get_instance_slots(obj),
                                'class-slots': _get_class_slots(obj),
                                'methods': [dict_to_alist({'name': name,
                                                           'symbol': Symbol(full_name + '.' + name),
                                                           'defined-in': defined_in(name, obj),
                                                           'args': safe_signature(value),
                                                           'documentation': _getdoc(value)})
                                            for name, value in
                                            inspect.getmembers(obj, inspect.isroutine)
                                            if not name.startswith('_') or name == '__init__'],
                                'direct-superclasses': [_class_symbol(c) for c in obj.__mro__[1:]],
                                'direct-subclasses': [_class_symbol(c) for c in subclasses]})
    elif kind == Symbol(':function'):
        return dict_to_alist(common_properties
                             | {'args': safe_signature(obj) or '(...)'})
    elif kind == Symbol(':variable'):
        del common_properties['documentation']
        return dict_to_alist(common_properties
                             | {'boundp': True,
                                'value': safe_str(obj)})
