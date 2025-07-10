from . import server, swank_common
from .swank_common import defslimefun, pp, python_eval


def module_string_for_prompt(name):
    return name if name != '__main__' else '>>'


@defslimefun
def create_repl(_target):
    # _target is always nil
    return [swank_common.initial_module, module_string_for_prompt(swank_common.initial_module)]


@defslimefun
def listener_eval(string):
    result = python_eval(string)
    if result is not None:
        pp(result)


@defslimefun
def listener_save_value(slimefun, *args):
    """Evaluate slimefun with args, and store to listener_saved_value, to
    retrieve with listener_get_value."""
    global listener_saved_value
    listener_saved_value = server.swank_eval([slimefun, *args])
    return True


@defslimefun
def listener_get_value():
    swank_common.last_result = listener_saved_value
    pp(listener_saved_value)


@defslimefun
def clear_repl_variables():
    swank_common.last_result = None
