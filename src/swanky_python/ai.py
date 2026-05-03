import contextlib
import io
import shutil
import subprocess
import traceback
from collections import defaultdict
from typing import NoReturn

from . import swank_common
from .swank_common import defslimefun, dict_to_alist, python_eval, repr

_fd = (shutil.which("fd")
       or shutil.which("fdfind")
       or FileNotFoundError("Neither 'fd' nor 'fdfind' was found on PATH"))


class ResponseComplete(Exception):
    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


def respond(message: str) -> NoReturn:
    raise ResponseComplete(message)


def glob(pattern: str, path=".") -> list[str]:
    cmd = [_fd, '--glob', '--color=never', pattern]
    if path != '.':
        cmd.append(path)
    return subprocess.check_output(cmd).decode().splitlines()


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
    prompt_n = None
    result_repr = None
    presentation_id = None
    response = None
    syntax_error = None

    try:
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            result = python_eval(code, globals(), ai=True)
    except ResponseComplete as exc:
        response = exc.message
    except SyntaxError as e:
        code = e.text[:e.offset - 1] + "⟦ERROR_HERE⟧" + e.text[e.offset - 1:]
        syntax_error = f"{code}\n{type(e).__name__}: {e.msg}"
    except Exception:
        tb_string = traceback.format_exc()

    if result is not None:
        prompt_n = len(In) - 1
        Out[prompt_n] = result
        result_repr = repr(result)
        presentation_id = len(swank_common.presentations)
        swank_common.presentations.append(result)

    return dict_to_alist({
        "stdout": stdout.getvalue(),
        "stderr": stderr.getvalue(),
        "tb_string": tb_string,
        "response": response,
        "syntax_error": syntax_error,
        "result_prompt_n": prompt_n,
        "result_repr": result_repr,
        "result_presentation_id": presentation_id,
    })
