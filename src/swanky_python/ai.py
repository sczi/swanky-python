import contextlib
import io
import traceback
from typing import NoReturn

from .swank_common import defslimefun, python_eval


class ResponseComplete(Exception):
    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


def respond(message: str) -> NoReturn:
    raise ResponseComplete(message)


In = {}
Out = {}


@defslimefun
def eval(code, depth):
    In[depth] = code
    stdout = io.StringIO()
    stderr = io.StringIO()
    result = None
    response = None

    try:
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            result = python_eval(code, globals(), ai=True)
    except ResponseComplete as exc:
        response = exc.message
    except Exception:
        traceback.print_exc(file=stderr)

    output = f"<repl_stdout>\n{stdout.getvalue()}</repl_stdout>"
    error_output = stderr.getvalue()
    if error_output:
        output += f"\n<repl_stderr>\n{error_output}</repl_stderr>"
    if result:
        output += f"\nOut[{depth}]: {result}\n"
        Out[depth] = result
    if response is not None:
        return output, response
    return output
