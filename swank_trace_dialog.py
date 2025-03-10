import itertools
import sys
from functools import wraps

from sexpdata import Symbol

import swank_common
from swank_common import defslimefun, pydict, swank_send


traced_funcs = set()
id_gen = itertools.count()
traces = {}
traced_funcs_stack = []


def untrace(module, func_name):
    traced_funcs.remove((module, func_name))
    setattr(module, func_name, getattr(module, func_name).__wrapped__)
    return f"{func_name} is now untraced for trace dialog"

@defslimefun
def dialog_toggle_trace(name):
    if '.' in name:
        module_name, func_name = name.rsplit('.', 1)
    else:
        func_name = name
        if name in pydict():
            module_name = swank_common.module
        else:
            module_name = 'builtins'

    module = sys.modules[module_name]
    func = getattr(module, func_name)

    if (module, func_name) in traced_funcs and hasattr(func, '__wrapped__'):
        return untrace(module, func_name)
    else:
        @wraps(func)
        def traced_func(*args, **kwds):
            id = next(id_gen)
            level = len(traced_funcs_stack)
            parent = traced_funcs_stack[-1] if level > 0 else None
            arg_list = list(args)
            for key, value in kwds.items():
                arg_list.extend([key, value])

            traces[id] = {'id': id,
                          'parent': parent,
                          'spec': Symbol(module_name + '.' + func_name),
                          'args': arg_list,
                          'retlist': ['swank-trace-dialog:still-inside'],
                          'level': level}
            swank_send({'stb/trace-enter': trace_elisp(id)})
            traced_funcs_stack.append(id)
            try:
                result = func(*args, **kwds)
            except BaseException as e:
                result = e
                raise
            finally:
                traced_funcs_stack.pop()
                traces[id]['retlist'] = [result]
                swank_send({'stb/trace-exit': trace_elisp(id)})
            return result

        setattr(module, func_name, traced_func)
        traced_funcs.add((module, func_name))
        return f"{name} is now traced for trace dialog"


def trace_elisp(id):
    trace = traces[id].copy()
    trace['args'] = map(str, trace['args'])
    trace['retlist'] = map(str, trace['retlist'])
    return trace


@defslimefun
def dialog_untrace_all():
    return [untrace(module, func_name) for module, func_name in traced_funcs.copy()]
