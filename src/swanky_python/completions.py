import logging

import jedi

from .swank_common import defslimefun, jedi_interpreter, jedi_location


@defslimefun('swank')
def fuzzy_completion_selected(_original_string, _completion):
    """This function exists to allow optimizing the completion sort order based on
    the completions the user selects. Not implemented yet."""


@defslimefun('swank')
def fuzzy_completions(prefix, module, *, limit=None, time_limit_in_msec=None):
    """Use jedi to get completions."""
    if '.' in prefix:
        name_start, _ = prefix.rsplit('.', maxsplit=1)
        name_start += '.'
    else:
        name_start = ""

    try:
        completions = [(name_start + completion.name, None, None, completion.type)
                       for completion in jedi_interpreter(prefix).complete(1, len(prefix), fuzzy=True)]
    except Exception:
        logging.info("jedi failed to complete: %s", prefix)
        completions = []

    if limit:
        completions = completions[:limit]

    return [completions,
            # interrupted-p always nil
            None]


@defslimefun('swank')
def fuzzy_file_completions(point, buffer, filename):
    return [(completion.name, completion.type) for completion in
            jedi.Script(buffer, path=filename).complete(*jedi_location(buffer, point), fuzzy=False)]
