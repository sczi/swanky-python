import contextlib
import html
import io
import os
import shutil
import subprocess
import sys
import traceback
from collections import defaultdict
from itertools import islice
from pathlib import Path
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


def read(path_or_paths, offset=1, limit=2000):
    if offset < 1:
        raise ValueError("offset must be >= 1")
    if limit < 0:
        raise ValueError("limit must be >= 0")

    if isinstance(path_or_paths, (str, os.PathLike)):
        paths = [path_or_paths]
    else:
        paths = path_or_paths

    for raw_path in paths:
        path = Path(raw_path)

        with path.open("r", encoding="utf-8") as f:
            lines = list(islice(f, offset - 1, offset - 1 + limit + 1))

        truncated = len(lines) > limit
        lines_to_print = lines[:limit]

        start_line = offset
        end_line = offset + len(lines_to_print) - 1 if lines_to_print else offset - 1

        escaped_path = html.escape(str(path), quote=True)

        print(
            f'<file_contents path="{escaped_path}" '
            f'start_line="{start_line}" '
            f'end_line="{end_line}" '
            f'truncated="{str(truncated).lower()}">'
        )

        for line in lines_to_print:
            sys.stdout.write(line)

        if lines_to_print and not lines_to_print[-1].endswith("\n"):
            print()

        print("</file_contents>")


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
