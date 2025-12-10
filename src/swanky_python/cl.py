import sys

from . import server
from .swank_common import defslimefun, defslimemacro, swank_environment


@defslimefun
def progn(*args):
    return args[-1]


@defslimemacro
def push(item, place):
    swank_environment.setdefault(place, []).append(item)


@defslimefun('cl:list')
def cllist(*items):
    return items


@defslimefun
def nth_value(n, list):
    return list[n]


@defslimefun
def packagep(name):
    return name in sys.modules


@defslimefun
def mapc(f, list):
    for item in list:
        swank_environment[f](item)


@defslimefun
def read_from_string(s):
    return s.strip('"')


@defslimefun
def getf(plist, indicator):
    if plist:
        index = plist.index(indicator)
        return plist[index + 1]


@defslimemacro
def let(vars, form):
    original_values = {}
    original_not_present = []

    for var in vars:
        if isinstance(var, (list, tuple)):
            var_name, var_init_form = var
        else:
            var_name = var
            var_init_form = None

        if var_name in swank_environment:
            original_values[var_name] = swank_environment[var_name]
        else:
            original_not_present.append(var_name)

        swank_environment[var_name] = server.swank_eval(var_init_form)

    result = server.swank_eval(form)

    swank_environment.update(original_values)
    for var_name in original_not_present:
        del swank_environment[var_name]

    return result


# just basic lambda, not supporting optional, keyword, or varargs
# dynamic scoped rather than lexical
@defslimemacro('cl:lambda')
def cllambda(lambda_list, form):
    return lambda *args: let(zip(lambda_list, args), form)
