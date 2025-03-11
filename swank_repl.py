import ast
import contextlib
import io
import logging
import re
import traceback

from sexpdata import Symbol

import debugger
import server
import swank_common
from debugger import (debugger_info_for_emacs, pydb_initial_frames,
                      pydb_is_stepping)
from swank import current_thread_id, lookup_presented_object
from swank_common import (Abort, bind, defslimefun, pydict, swank_recv,
                          swank_send)


@defslimefun
def create_repl(_target):
    # _target is always nil
    return [__name__, __name__]


@defslimefun
def listener_eval(string):
    last_expr, result, io_output = None, None, ""

    string = re.sub(r"#.\(swank:lookup-presented-object-or-lose (\d+).\)",
                    r"lookup_presented_object(\1)",
                    string)

    logging.info("evaling: %s", string)

    try:
        parsed = ast.parse(string, '<repl>')
        if parsed.body and isinstance(parsed.body[-1], ast.Expr):
            last_expr = parsed.body.pop()
        with io.StringIO() as out, contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            exec(compile(parsed, '<repl>', 'exec'), pydict())
            if last_expr:
                result = eval(compile(ast.Expression(last_expr.value), '<repl>', 'eval'), pydict())
            io_output = out.getvalue()
    except Exception as e:
        level = 1
        debugger.pydb_frames = [frame for frame, _lineno in traceback.walk_tb(e.__traceback__)]
        debugger.pydb_frames.reverse()
        debugger.pending_continuations.append(swank_common.id)
        swank_send([Symbol(':debug'), current_thread_id(), level,
                    *debugger_info_for_emacs(0, pydb_initial_frames)])
        swank_send([Symbol(':debug-activate'), current_thread_id(), level, None])
        msg = swank_recv()
        assert msg[:4] == [Symbol(':emacs-rex'), [Symbol('swank:sldb-abort')],
                           swank_common.module, current_thread_id()]
        id = msg[4]
        swank_send([Symbol(':return'), {'abort': None}, id])
        swank_send([Symbol(':debug-return'), current_thread_id(), level, pydb_is_stepping])
        raise Abort(repr(e))

    if io_output:
        swank_send([Symbol(':write-string'), io_output, None, current_thread_id()])
        assert swank_recv() == [Symbol(':write-done'), current_thread_id()]

    if result is not None:
        presentation_id = len(swank_common.presentations)
        swank_common.presentations.append(result)
        swank_send([Symbol(':presentation-start'),
                    presentation_id,
                    Symbol(':repl-result')])
        swank_send([Symbol(':write-string'), str(result), Symbol(':repl-result')])
        swank_send([Symbol(':presentation-end'),
                    presentation_id,
                    Symbol(':repl-result')])
        swank_send([Symbol(':write-string'), '\n', Symbol(':repl-result')])


@defslimefun
def listener_save_value(slimefun, *args):
    """Evaluate slimefun with args, and store to listener_saved_value, to
    retrieve with listener_get_value."""
    global listener_saved_value
    listener_saved_value = server.swank_eval([slimefun, *args])
    return True


@defslimefun
def listener_get_value():
    with bind('swank_common', 'module', 'swank_repl'):
        listener_eval('listener_saved_value')
