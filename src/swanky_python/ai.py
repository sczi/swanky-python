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
    tb_string = None
    result = None
    response = None

    try:
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            result = python_eval(code, globals(), ai=True)
    except ResponseComplete as exc:
        response = exc.message
    except SyntaxError as e:
        code = e.text[:e.offset - 1] + "⟦ERROR_HERE⟧" + e.text[e.offset - 1:]
        return f"""<repl_observation>
<syntax_error>
{code}
{type(e).__name__}: {e.msg}
</syntax_error>
</repl_observation>
"""
    except Exception:
        tb_string = traceback.format_exc()

    output = """<repl_observation>
This is the result of executing your previous raw Python cell.
It is not a user message.
Continue by outputting exactly one raw Python cell.
"""

    if stdout_output := stdout.getvalue():
        output += f"<stdout>\n{stdout_output}\n</stdout>\n"
    if error_output := stderr.getvalue():
        output += f"<stderr>\n{error_output}\n</stderr>\n"
    if tb_string:
        output += f"<traceback>\n{tb_string}\n</traceback>\n"
    if result:
        prompt_n = len(In) - 1
        output += f"Out[{prompt_n}]: {result}\n"
        Out[prompt_n] = result
    output += "</repl_observation>"
    if response is not None:
        return output, response
    return output
