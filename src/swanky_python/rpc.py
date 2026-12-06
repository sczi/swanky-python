import itertools
from typing import Any

from sexpdata import Symbol

from .swank_common import Abort, SwankImage, request, swank_send, wait_for_event

tag_gen = itertools.count()


def emacs_rpc(fn, *args):
    tag_id = next(tag_gen)
    swank_send([Symbol(':ed-rpc'), request.thread, tag_id, Symbol(fn), *args])
    response = wait_for_event([Symbol(':emacs-return'), request.thread, tag_id, Any])[3]
    if response[0] != Symbol(':ok'):  # :abort, :error or :ed-rpc-forbidden
        raise Abort(f"emacs rpc {fn} failed: {response}")
    return response[1]


def emacs_position_content_filename():
    """Return the current position, buffer contents, and filename.  In a
    repl, filename is nil,  buffer is the current input, and position is relative to
    the start of the current prompt."""
    return emacs_rpc('slime-py-rpc-position-contents-filename')


def emacs_autoimport(name, all=False):
    """Prompt in emacs for a list of candidates to import for name. Then
    evaluate the import and add it to the buffer."""
    emacs_rpc('slime-py--import', name, all)


def y_or_n_p(question):
    """Prompt a y/n question in emacs and return True/False."""
    if request.is_ai_request:
        return True
    else:
        tag_id = next(tag_gen)
        swank_send([Symbol(':y-or-n-p'), request.thread, tag_id, question])
        return bool(wait_for_event([Symbol(':emacs-return'),
                                    request.thread,
                                    tag_id,
                                    Any])[3])


def background_message(message):
    """Show message in emacs."""
    swank_send([Symbol(':background-message'), message])


def write_image(image: SwankImage):
    """
    Display an image in emacs' slime REPL.

    Args:
        type: The type of the image — jpeg, png, etc
        data: Binary image data
        string: alternate text
    """
    swank_send([Symbol(':write-image'), *image.to_emacs()])


def inspector_reinspect(parts):
    """Refresh the inspector in emacs with parts. Doesn't wait for a reply, so it
    works in threads that aren't handling a request from emacs."""
    swank_send([Symbol(':ed-rpc-no-wait'), Symbol('slime-py--inspector-reinspect'), parts])
