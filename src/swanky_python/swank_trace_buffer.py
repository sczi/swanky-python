from sexpdata import Symbol

from . import swank_trace_dialog
from .inspector import inspect_object
from .swank_common import defslimefun, swank_send


def inspect_in_emacs(object):
    swank_send([Symbol(':inspect'), inspect_object(object), None, None])


@defslimefun
def _inspect_trace_part(id, index, arg_or_retval):
    if arg_or_retval == Symbol(':arg'):
        object = swank_trace_dialog.traces[id]['args'][index]
    else:
        object = swank_trace_dialog.traces[id]['retlist'][index]

    inspect_in_emacs(object)
    return "ok"


@defslimefun
def _inspect_trace(id):
    inspect_in_emacs(swank_trace_dialog.traces[id])
    return "ok"
