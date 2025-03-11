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


def untrace(module_or_class, func_name):
    traced_funcs.remove((module_or_class, func_name))
    setattr(module_or_class, func_name, getattr(module_or_class, func_name).__wrapped__)
    return f"{func_name} is now untraced for trace dialog"

@defslimefun
def dialog_toggle_trace(name):
    module_name, class_name, func_name = '', '', ''
    if '.' in name:
        module_name, func_name = name.rsplit('.', 1)

        # if it's a Class not a module
        if module_name.rsplit('.', 1)[-1][0].isupper():
            if '.' in module_name:
                module_name, class_name = module_name.rsplit('.', 1)
            else:
                module_name, class_name = '', module_name

    if not module_name:
        if not func_name:
            func_name = name
        if class_name and class_name in pydict() or func_name in pydict():
            module_name = swank_common.module
        else:
            module_name = 'builtins'

    module_or_class = sys.modules[module_name]
    if class_name:
        module_or_class = getattr(module_or_class, class_name)
    func = getattr(module_or_class, func_name)
    if class_name:
        full_name = module_name + '.' + class_name + '.' + func_name
    else:
        full_name = module_name + '.' + func_name

    if (module_or_class, func_name) in traced_funcs and hasattr(func, '__wrapped__'):
        return untrace(module_or_class, func_name)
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
                          'spec': full_name,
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
