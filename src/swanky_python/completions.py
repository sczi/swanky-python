from .swank_common import defslimefun, get_jedi


@defslimefun('swank')
def fuzzy_completion_selected(_original_string, _completion):
    """This function exists to allow optimizing the completion sort order based on
    the completions the user selects. Not implemented yet."""


@defslimefun('swank')
def fuzzy_completions(prefix, module, *, limit=None, time_limit_in_msec=None):
    """Use jedi to get completions."""
    j, position = get_jedi()
    completions = [(completion.name, None, None, completion.type)
                   for completion in j.complete(*position, fuzzy=True)]

    if limit:
        completions = completions[:limit]

    return [completions,
            # interrupted-p always nil
            None]
