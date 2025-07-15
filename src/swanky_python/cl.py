import sys

from . import swank_common
from .swank_common import defslimefun, defslimemacro


@defslimefun
def progn(*args):
    return args[-1]


@defslimemacro
def push(item, place):
    swank_common.swank_environment.setdefault(place, []).append(item)


@defslimefun
def list(*items):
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
        swank_common.swank_environment[f](item)


@defslimefun
def read_from_string(s):
    return s.strip('"')


@defslimefun
def getf(plist, indicator):
    if plist:
        index = plist.index(indicator)
        return plist[index + 1]
