import ctypes
import gc
import logging
import re
import types
import weakref
from collections import defaultdict
from types import CodeType, FunctionType

# -----------------------------------------------------------------------------
#  Copyright (C) 2000 Thomas Heller
#  Copyright (C) 2008 Pauli Virtanen <pav@iki.fi>
#  Copyright (C) 2012  The IPython Development Team
#
#  Distributed under the terms of the BSD License.  The full license is in
#  the file COPYING, distributed as part of this software.
# -----------------------------------------------------------------------------
#
# This IPython module is written by Pauli Virtanen, based on the autoreload
# code by Thomas Heller.

# -----------------------------------------------------------------------------
# Imports
# -----------------------------------------------------------------------------


ctypes.pythonapi.PyFunction_SetClosure.argtypes = [ctypes.py_object, ctypes.py_object]

all_old_objects = defaultdict(lambda: defaultdict(set))

# list of regex, where names won't be autoreloaded if they match
autoreload_blacklist: list[str] = ['__org_babel_python_format_value']

# needs to be a dict to keep a reference to function, so that it will stay alive
# in autoreload's old_objects, which holds weakrefs, so autoreload can
# automatically untrace the old function and trace the new
traced_funcs: dict[CodeType, FunctionType] = {}

func_attrs = [
    "__annotations__",
    "__type_params__",
    "__code__",
    "__defaults__",
    "__kwdefaults__",
    "__doc__",
    "__dict__",
]


def update_function(old, new):
    """Upgrade the code object of a function"""
    ctypes.pythonapi.PyFunction_SetClosure(old, new.__closure__)
    for name in func_attrs:
        setattr(old, name, getattr(new, name))


def update_instances(old, new):
    """Use garbage collector to find all instances that refer to the old
    class definition and update their __class__ to point to the new class
    definition"""

    refs = gc.get_referrers(old)

    for ref in refs:
        if type(ref) is old:
            object.__setattr__(ref, "__class__", new)


def update_class(old, new):
    """Replace stuff in the __dict__ of a class, and upgrade
    method code objects, and add new methods, if any"""
    for key in list(old.__dict__.keys()):
        old_obj = getattr(old, key)
        try:
            new_obj = getattr(new, key)
            # explicitly checking that comparison returns True to handle
            # cases where `==` doesn't return a boolean.
            if (old_obj == new_obj) is True:
                continue
        except AttributeError:
            # obsolete attribute: remove it
            try:
                delattr(old, key)
            except (AttributeError, TypeError):
                pass
            continue
        except ValueError:
            # can't compare nested structures containing
            # numpy arrays using `==`
            pass

        if update_generic(old_obj, new_obj):
            continue

        try:
            setattr(old, key, getattr(new, key))
        except (AttributeError, TypeError):
            pass  # skip non-writable attributes

    for key in list(new.__dict__.keys()):
        if key not in list(old.__dict__.keys()):
            try:
                setattr(old, key, getattr(new, key))
            except (AttributeError, TypeError):
                pass  # skip non-writable attributes

    # update all instances of class
    update_instances(old, new)


def update_property(old, new):
    """Replace get/set/del functions of a property"""
    update_generic(old.fdel, new.fdel)
    update_generic(old.fget, new.fget)
    update_generic(old.fset, new.fset)


def isinstance2(a, b, typ):
    return isinstance(a, typ) and isinstance(b, typ)


UPDATE_RULES = [
    (lambda a, b: isinstance2(a, b, type), update_class),
    (lambda a, b: isinstance2(a, b, types.FunctionType), update_function),
    (lambda a, b: isinstance2(a, b, property), update_property),
]
UPDATE_RULES.extend(
    [
        (
            lambda a, b: isinstance2(a, b, types.MethodType),
            lambda a, b: update_function(a.__func__, b.__func__),
        ),
    ]
)


def update_generic(a, b):
    for type_check, update in UPDATE_RULES:
        if type_check(a, b):
            update(a, b)
            return True
    return False


def reloadable_items(globals):
    """Return name, obj for all names in globals that aren't blacklisted."""
    for name, obj in globals.items():
        if not any(re.fullmatch(regex, name) for regex in autoreload_blacklist):
            yield name, obj


def autoreload_setup(globals):
    """Run this before evaling code, then autoreload after."""
    old_objects = all_old_objects[globals['__name__']]
    for name, obj in reloadable_items(globals):
        try:
            old_objects[name].add(weakref.ref(obj))
        except TypeError:
            pass


def same_name(obj1, obj2):
    try:
        return obj1.__module__ == obj2.__module__ and obj1.__qualname__ == obj2.__qualname__
    except AttributeError:
        return False


def autoreload(globals):
    old_objects = all_old_objects[globals['__name__']]
    for name, new_obj in reloadable_items(globals):
        try:
            if weakref.ref(new_obj) not in old_objects[name]:
                for old_weakref in list(old_objects[name]):
                    old_obj = old_weakref()
                    if old_obj is not None:
                        if same_name(old_obj, new_obj):
                            logging.info(f"updating: {name}")

                            if isinstance2(old_obj, new_obj, FunctionType):
                                if old_obj.__code__ in traced_funcs:
                                    del traced_funcs[old_obj.__code__]
                                    traced_funcs[new_obj.__code__] = new_obj

                            update_generic(old_obj, new_obj)
                    else:
                        old_objects[name].remove(old_weakref)
        except TypeError:
            continue
