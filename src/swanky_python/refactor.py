import jedi
from jedi import RefactoringError

from .swank_common import Abort, defslimefun, jedi_location


def extract_helper(refactor_function, new_name, start, end):
    from .rpc import emacs_position_content_filename
    position, content, filename = emacs_position_content_filename()
    j = jedi.Script(content, path=filename)

    if start and end:
        position = jedi_location(content, start)
        until_line, until_column = jedi_location(content, end - 1)
    else:
        position = jedi_location(content, position)
        until_line = until_column = None

    try:
        refactoring = refactor_function(j, *position, new_name=new_name,
                                        until_line=until_line, until_column=until_column)
    except RefactoringError as e:
        raise Abort(f"Refactoring error: {e}")

    refactoring.apply()


@defslimefun
def extract_variable(new_name, start=None, end=None):
    extract_helper(jedi.Script.extract_variable, new_name, start, end)


@defslimefun
def extract_function(new_name, start=None, end=None):
    extract_helper(jedi.Script.extract_function, new_name, start, end)
