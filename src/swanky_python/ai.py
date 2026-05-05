import contextlib
import html
import io
import os
import pathlib  # noqa: F401
import shutil
import subprocess
import sys
import traceback
from collections import defaultdict
from itertools import islice
from pathlib import Path
from typing import Iterable, NoReturn

from . import swank_common
from .ast_edits import (add_after, add_before, add_imports,  # noqa: F401
                        add_method, delete, replace, replace_function_body)
from .swank_common import defslimefun, dict_to_alist, python_eval, repr

FDFIND = shutil.which("fd") or shutil.which("fdfind")
RIPGREP = shutil.which("rg")

if not FDFIND:
    raise FileNotFoundError("Neither 'fd' nor 'fdfind' was found on PATH")
if not RIPGREP:
    raise RuntimeError("ripgrep is not installed or `rg` is not on PATH")


class ResponseComplete(Exception):
    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


def respond(message: str) -> NoReturn:
    raise ResponseComplete(message)


def glob(pattern: str, path=".") -> list[str]:
    cmd = [FDFIND, '--glob', '--color=never', pattern]
    if path != '.':
        cmd.append(path)
    return subprocess.check_output(cmd).decode().splitlines()


def _xml_escape_attr(value: object) -> str:
    return html.escape(str(value), quote=True)


def read(path_or_paths, offset=1, limit=2000) -> None:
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

        print(
            f'<file_contents path="{_xml_escape_attr(path)}" '
            f'start_line="{start_line}" '
            f'end_line="{end_line}" '
            f'truncated="{str(truncated).lower()}">'
        )

        for line in lines_to_print:
            sys.stdout.write(line)

        if lines_to_print and not lines_to_print[-1].endswith("\n"):
            print()

        print("</file_contents>")


def grep(
    pattern: str,
    path: str | Path = ".",
    *,
    recursive: bool = True,
    ignore_case: bool = False,
    file_types: Iterable[str] | None = None,
    exclude: Iterable[str] | None = None,
    context_lines: int = 0,
    regex: bool = True,
) -> None:
    """
    Search files using ripgrep and print raw rg output wrapped in a grep_results tag.
    """

    if not pattern:
        raise ValueError("pattern must not be empty")

    cmd = [RIPGREP, '--line-number']

    if ignore_case:
        cmd.append("--ignore-case")

    if not recursive:
        cmd.append("--max-depth=1")

    if context_lines > 0:
        cmd.extend(["--context", str(context_lines)])

    if not regex:
        cmd.append("--fixed-strings")

    if file_types:
        for ext in file_types:
            ext = ext.lstrip(".")
            cmd.extend(["--glob", f"*.{ext}"])

    if exclude:
        for item in exclude:
            cmd.extend(["--glob", f"!{item}"])

    cmd.extend([pattern, str(path)])

    print(f'<grep_results source="ripgrep" pattern="{_xml_escape_attr(pattern)}" path="{_xml_escape_attr(path)}">')
    result = subprocess.run(cmd,
                            stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE,
                            text=True)
    sys.stdout.write(result.stdout)
    sys.stderr.write(result.stderr)
    print("</grep_results>")


def edit(file, old_string, new_string):
    with open(file, "r", encoding="utf-8") as f:
        content = f.read()

    count = content.count(old_string)

    if count == 0:
        raise Exception("old_string not found in file")

    if count > 1:
        raise Exception(
            "Found multiple matches for old_string. Provide more surrounding lines in old_string to identify the correct match."
        )

    updated_content = content.replace(old_string, new_string, 1)

    with open(file, "w", encoding="utf-8") as f:
        f.write(updated_content)


def repl_globals():
    tools = ('respond', 'glob', 'read', 'grep', 'edit', 'replace_function_body',
             'replace', 'add_method', 'add_before', 'add_after', 'delete',
             'add_imports', 'os', 'subprocess', 'pathlib', 'Path')
    g = globals()
    return {'__name__': '__repl__',
            **{tool: g[tool] for tool in tools}}


# All_In[session_id] contains a list of str, like IPython In
sessions_In: defaultdict[str, list[str]] = defaultdict(list)
# All_Out[session_id] contains a dict of prompt number -> return val
# like IPython Out
sessions_Out: defaultdict[str, dict[int, str]] = defaultdict(dict)
sessions_globals: defaultdict[str, dict] = defaultdict(repl_globals)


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
            result = python_eval(code, sessions_globals[session_id], ai=True)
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
