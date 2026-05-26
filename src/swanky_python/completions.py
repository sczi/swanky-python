from .swank_common import defslimefun, get_jedi, jedilock
from .rpc import background_message

completions = []


# work around https://github.com/davidhalter/jedi/issues/1990
# when that issue is fixed, remove this
def _jedi_safe_complete(jedi_object, position, **kwargs):
    try:
        return jedi_object.complete(*position, **kwargs)
    except AttributeError as e:
        if 'with_generics' not in str(e):
            raise

        background_message('Awaiting fix for Jedi #1990: completions unavailable for this expression')
        return []


@defslimefun('swank')
def fuzzy_completion_selected(_original_string, _completion):
    """This function exists to allow optimizing the completion sort order based on
    the completions the user selects. Not implemented yet."""


@defslimefun('swank')
@jedilock
def fuzzy_completions(prefix, module, *, limit=None, time_limit_in_msec=None):
    """Use jedi to get completions."""
    global completions

    j, position = get_jedi()
    completions = _jedi_safe_complete(j, position, fuzzy=True)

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

    j, position = get_jedi()
    completions = _jedi_safe_complete(j, position)

    return [(completion.name, completion.type)
            for completion in completions]


@defslimefun('swank')
def simple_completions(_string, _package):
    return basic_completions(_string, _package)
