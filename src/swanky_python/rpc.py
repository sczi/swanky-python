import itertools
from typing import Any

from sexpdata import Symbol

from . import swank_common
from .swank_common import swank_send, wait_for_event

tag_gen = itertools.count()


def emacs_rpc(fn, *args):
    tag_id = next(tag_gen)
    swank_send([Symbol(':ed-rpc'), swank_common.thread, tag_id, Symbol(fn), *args])
    response = wait_for_event([Symbol(':emacs-return'), swank_common.thread, tag_id, Any])[3]
    assert response[0] == Symbol(':ok')
    return response[1]
