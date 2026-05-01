import contextlib
import io
import traceback
from typing import NoReturn

from .swank_common import defslimefun

USER_RESPONSE_ID = "8cc8f4f9-614e-481d-a69c-74e52d583e1a"
USER_RESPONSE_START = f"user-response-start-{USER_RESPONSE_ID}"
USER_RESPONSE_END = f"user-response-end-{USER_RESPONSE_ID}"


class ResponseComplete(Exception):
    pass


def respond(message: str) -> NoReturn:
    print(USER_RESPONSE_START, message, USER_RESPONSE_END, sep='')
    raise ResponseComplete


@defslimefun
def eval(code):
    stdout = io.StringIO()
    stderr = io.StringIO()

    try:
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            exec(code, globals(), globals())
    except ResponseComplete:
        pass
    except Exception:
        traceback.print_exc(file=stderr)

    output = stdout.getvalue()
    error_output = stderr.getvalue()
    if error_output:
        output += f"\nSTDERR OUTPUT:\n{error_output}"
    return output
