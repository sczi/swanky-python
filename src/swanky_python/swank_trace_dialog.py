import itertools
import sys
from functools import wraps

from sexpdata import Symbol

from .swank_common import defslimefun, resolve_name, swank_send

traced_funcs = set()
id_gen = itertools.count()
traces = {}
traced_funcs_stack = []
in_traced_func = False


def untrace(module_or_class, func_name):
    traced_funcs.remove((module_or_class, func_name))
    setattr(module_or_class, func_name, getattr(module_or_class, func_name).__wrapped__)
    return f"{func_name} is now untraced for trace dialog"


@defslimefun
def dialog_toggle_trace(name):
    if '.' in name:
        module_or_class, func_name = name.rsplit('.', maxsplit=-1)
        module_or_class, _module = resolve_name(module_or_class)
        func = getattr(module_or_class, func_name)
    else:
        func_name = name
        func, module = resolve_name(name)
        module_or_class = sys.modules[module]

    if (module_or_class, func_name) in traced_funcs and hasattr(func, '__wrapped__'):
        return untrace(module_or_class, func_name)
    else:
        @wraps(func)
        def traced_func(*args, **kwds):
            global in_traced_func
            if in_traced_func:
                return func(*args, **kwds)

            in_traced_func = True
            id = next(id_gen)
            level = len(traced_funcs_stack)
            parent = traced_funcs_stack[-1] if level > 0 else None
            arg_list = list(args)
            for key, value in kwds.items():
                arg_list.extend([key, value])

            traces[id] = {'id': id,
                          'parent': parent,
                          'spec': Symbol(func_name),
                          'args': arg_list,
                          'retlist': ['swank-trace-dialog:still-inside'],
                          'level': level}
            swank_send({'stb/trace-enter': trace_elisp(id)})
            traced_funcs_stack.append(id)
            try:
                in_traced_func = False
                result = func(*args, **kwds)
            except BaseException as e:
                result = e
                raise
            finally:
                in_traced_func = True
                traced_funcs_stack.pop()
                traces[id]['retlist'] = [result]
                swank_send({'stb/trace-exit': trace_elisp(id)})
                in_traced_func = False
            return result

        setattr(module_or_class, func_name, traced_func)
        traced_funcs.add((module_or_class, func_name))
        return f"{name} is now traced for trace dialog"


def trace_elisp(id):
    trace = traces[id].copy()
    trace['args'] = map(str, trace['args'])
    trace['retlist'] = map(str, trace['retlist'])
    return trace


@defslimefun
def dialog_untrace_all():
    return [untrace(module_or_class, func_name) for module_or_class, func_name in traced_funcs.copy()]
