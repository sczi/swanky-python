import inspect
import itertools
from sys import monitoring

from sexpdata import Symbol

from .IPython.autoreload import traced_funcs
from .swank_common import defslimefun, repr, resolve_name, swank_send

id_gen = itertools.count()
traces = {}
traced_funcs_stack = []


def trace_entry(code, _instruction_offset):
    if func := traced_funcs.get(code):
        frame = inspect.currentframe().f_back
        args, varargs, keywords, locals = inspect.getargvalues(frame)
        id = next(id_gen)
        level = len(traced_funcs_stack)
        parent = traced_funcs_stack[-1] if level > 0 else None
        arg_list = [locals[arg] for arg in args]
        if varargs:
            arg_list += locals[varargs]
        if keywords:
            arg_list += [[key, locals[key]] for key in locals[keywords]]

        traces[id] = {'id': id,
                      'parent': parent,
                      'spec': Symbol(func.__qualname__),
                      'args': arg_list,
                      'retlist': ['swank-trace-dialog:still-inside'],
                      'level': level}
        swank_send({'stb/trace-enter': trace_elisp(id)})
        traced_funcs_stack.append(id)


def trace_return(code, _instruction_offset, retval):
    if code in traced_funcs:
        id = traced_funcs_stack.pop()
        traces[id]['retlist'] = [retval]
        swank_send({'stb/trace-exit': trace_elisp(id)})


def trace_unwind(code, _instruction_offset, exception):
    trace_return(code, _instruction_offset, exception)


def untrace(code):
    func = traced_funcs.pop(code)
    if not traced_funcs:
        monitoring.set_events(3, monitoring.events.NO_EVENTS)
    return f"{func.__qualname__} is now untraced for trace dialog"


@defslimefun
def dialog_toggle_trace(name):
    func, _name = resolve_name(name)
    code = func.__code__

    if code in traced_funcs:
        return untrace(code)
    else:
        traced_funcs[code] = func
        monitoring.set_events(3, monitoring.events.PY_START
                              | monitoring.events.PY_RETURN
                              | monitoring.events.PY_UNWIND)
        return f"{func.__qualname__} is now traced for trace dialog"


def trace_elisp(id):
    trace = traces[id].copy()
    trace['args'] = map(repr, trace['args'])
    trace['retlist'] = map(repr, trace['retlist'])
    return trace


@defslimefun
def dialog_untrace_all():
    return [untrace(code) for code in list(traced_funcs.keys())]
