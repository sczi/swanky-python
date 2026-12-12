from .swank_common import defslimefun, jedi_retrying, jedilock

completions = []


@defslimefun('swank')
def fuzzy_completion_selected(_original_string, _completion):
    """This function exists to allow optimizing the completion sort order based on
    the completions the user selects. Not implemented yet."""


@defslimefun('swank')
@jedilock
def fuzzy_completions(prefix, module, *, limit=None, time_limit_in_msec=None):
    """Use jedi to get completions."""
    global completions

    completions = jedi_retrying(lambda j, position: j.complete(*position, fuzzy=True))

    if limit:
        completions = completions[:limit]

    # name, type, fully qualified symbol name, chunks
    return [[(completion.name, completion.type, None, None)
             for completion in completions],
            # interrupted-p always nil
            None]


@defslimefun
def full_name_of_candidate(name):
    for completion in completions:
        if completion.name == name:
            return completion.full_name or completion.name

    raise LookupError(f"No completion candidate found for {name}")


@defslimefun('swank:completions')
@jedilock
def basic_completions(_string, _package):
    """Use jedi to get completions."""
    global completions

    completions = jedi_retrying(lambda j, position: j.complete(*position))

    return [(completion.name, completion.type)
            for completion in completions]


@defslimefun('swank')
def simple_completions(_string, _package):
    return basic_completions(_string, _package)
