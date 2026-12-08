import itertools
import sys

from more_itertools import nth
from sexpdata import Symbol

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
def mapcar(f, list):
    return map(f, list)


@defslimefun
def remove_if_not(f, list):
    return filter(f, list)


@defslimefun
def concatenate(result_type, *sequences):
    if result_type == Symbol('cl:string'):
        return ''.join(sequences)
    else:
        raise NotImplementedError("cl:concatenate unsupported result-type")


@defslimemacro('cl:and')
def cland(*forms):
    value = True
    for form in forms:
        if not (value := server.swank_eval(form)):
            break
    return value


@defslimemacro('cl:unwind-protect')
def unwind_protect(form, *cleanup):
    try:
        return server.swank_eval(form)
    finally:
        for c in cleanup:
            server.swank_eval(c)


@defslimefun('cl:>')
def clgreater(*args):
    return all(x > y for x, y in itertools.pairwise(args))


@defslimefun
def length(obj):
    return len(obj)


@defslimefun
def string_equal(s1, s2, end1=None, end2=None):
    if end1 is not None:
        s1 = s1[:end1]

    if end2 is not None:
        s2 = s2[:end2]

    return s1 == s2


@defslimefun
def string_downcase(s):
    return s.lower()


@defslimefun
def list_all_packages():
    return sys.modules.keys()


@defslimefun
def package_name(package):
    return package


@defslimefun
def append(*lists):
    return itertools.chain(*lists)


@defslimefun
def first(seq):
    return nth(seq, 0)


@defslimefun
def second(seq):
    return nth(seq, 1)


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
