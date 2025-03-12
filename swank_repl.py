import server
from swank_common import (bind, defslimefun, pp, python_eval)


@defslimefun
def create_repl(_target):
    # _target is always nil
    return [__name__, __name__]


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
    with bind('swank_common', 'module', 'swank_repl'):
        listener_eval('listener_saved_value')
