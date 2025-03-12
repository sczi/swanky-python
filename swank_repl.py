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
from debugger import debugger_info_for_emacs, initial_frame_count
from swank import current_thread_id, lookup_presented_object
from swank_common import (NoResponse, bind, defslimefun, pp, pydict,
    swank_recv, swank_send, swank_write_string, wait_for_event)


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
        debugger.exception = e
        debugger.frames = [frame for frame, _lineno in traceback.walk_tb(e.__traceback__)]
        debugger.frames.reverse()
        debugger.pending_continuations.append(swank_common.id)
        swank_send([Symbol(':debug'), current_thread_id(), debugger.level,
                    *debugger_info_for_emacs(0, initial_frame_count)])
        swank_send([Symbol(':debug-activate'), current_thread_id(), debugger.level, None])
        server.handle_msg(swank_recv())
        raise NoResponse()

    if io_output:
        swank_write_string(io_output, None, current_thread_id())
        wait_for_event([Symbol(':write-done'), current_thread_id()])

    if result is not None:
        pp(result)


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
