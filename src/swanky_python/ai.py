import contextlib
import io
import traceback
from collections import defaultdict
from typing import NoReturn

from .swank_common import defslimefun, python_eval


class ResponseComplete(Exception):
    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


def respond(message: str) -> NoReturn:
    raise ResponseComplete(message)


# All_In[session_id] contains a list of str, like IPython In
sessions_In: defaultdict[str, list[str]] = defaultdict(list)
# All_Out[session_id] contains a dict of prompt number -> return val
# like IPython Out
sessions_Out: defaultdict[str, dict[int, str]] = defaultdict(dict)


@defslimefun
def eval(code, session_id):
    global In, Out
    In = sessions_In[session_id]
    Out = sessions_Out[session_id]
    In.append(code)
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
        prompt_n = len(In) - 1
        output += f"\nOut[{prompt_n}]: {result}\n"
        Out[prompt_n] = result
    if response is not None:
        return output, response
    return output
