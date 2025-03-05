import ast
import contextlib
import io
import logging
import re
import sys

from sexpdata import Symbol

from swank import current_thread_id, lookup_presented_object
import swank_common
from swank_common import defslimefun, swank_recv, swank_send


@defslimefun
def create_repl(_target):
    # _target is always nil
    return [__name__, __name__]


@defslimefun
def listener_eval(string):
    dict = sys.modules[swank_common.module].__dict__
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
            exec(compile(parsed, '<repl>', 'exec'), dict)
            if last_expr:
                result = eval(compile(ast.Expression(last_expr.value), '<repl>', 'eval'), dict)
            io_output = out.getvalue()
    except Exception as e:
        result = e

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
