import jedi
from jedi import RefactoringError

from .swank_common import Abort, defslimefun, jedi_location


def generic_refactor(refactor_function, start=None, end=None, **kwargs):
    from .rpc import emacs_position_content_filename
    position, content, filename = emacs_position_content_filename()
    j = jedi.Script(content, path=filename)

    if start and end:
        position = jedi_location(content, start)
        kwargs['until_line'], kwargs['until_column'] = jedi_location(content, end - 1)
    else:
        position = jedi_location(content, position)

    try:
        refactoring = refactor_function(j, *position, **kwargs)
    except RefactoringError as e:
        raise Abort(f"Refactoring error: {e}")

    refactoring.apply()


@defslimefun
def extract_variable(new_name, start=None, end=None):
    generic_refactor(jedi.Script.extract_variable, start, end, new_name=new_name)


@defslimefun
def extract_function(new_name, start=None, end=None):
    generic_refactor(jedi.Script.extract_function, start, end, new_name=new_name)


@defslimefun
def inline():
    generic_refactor(jedi.Script.inline)


@defslimefun
def rename(new_name):
    generic_refactor(jedi.Script.rename, new_name=new_name)
