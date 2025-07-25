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


def emacs_position_content_filename():
    """Return the current position, buffer contents, and filename.  In a
repl, filename is nil,  buffer is the current input, and position is relative to
the start of the current prompt."""
    return emacs_rpc('slime-py-rpc-position-contents-filename')
