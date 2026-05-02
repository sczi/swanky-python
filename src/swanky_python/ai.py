import contextlib
import io
import traceback
from typing import NoReturn

from .swank_common import defslimefun, python_eval

USER_RESPONSE_ID = "8cc8f4f9-614e-481d-a69c-74e52d583e1a"
USER_RESPONSE_START = f"user-response-start-{USER_RESPONSE_ID}"
USER_RESPONSE_END = f"user-response-end-{USER_RESPONSE_ID}"


class ResponseComplete(Exception):
    pass


def respond(message: str) -> NoReturn:
    print(USER_RESPONSE_START, message, USER_RESPONSE_END, sep='')
    raise ResponseComplete


In = {}
Out = {}


@defslimefun
def eval(code, depth):
    In[depth] = code
    stdout = io.StringIO()
    stderr = io.StringIO()
    result = None

    try:
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            result = python_eval(code, globals(), ai=True)
    except ResponseComplete:
        pass
    except Exception:
        traceback.print_exc(file=stderr)

    output = f"<repl_stdout>\n{stdout.getvalue()}</repl_stdout>"
    error_output = stderr.getvalue()
    if error_output:
        output += f"\n<repl_stderr>\n{error_output}</repl_stderr>"
    if result:
        output += f"\nOut[{depth}]: {result}\n"
        Out[depth] = result
    return output
