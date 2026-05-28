import io

from . import server, swank_common, rpc
from .swank_common import defslimefun, pp, python_eval

# a dict mapping python classes to functions that will display that class
repl_image_handlers = {}

# max image size in pixels
MAX_IMAGE_SIZE = 800

try:
    import matplotlib
    from matplotlib.artist import Artist
    from matplotlib.container import Container
    from matplotlib.colorbar import Colorbar

    matplotlib.use("Agg")

    def display_figure(fig):
        if fig.axes:
            buffer = io.BytesIO()
            fig.savefig(buffer, format="png", bbox_inches="tight", pad_inches=0.03)
            rpc.write_image('png', buffer.getvalue(), "plot")
        else:
            pp(fig)

    def display_container(obj):
        for child in obj.get_children():
            if render_result_image(child):
                return
        pp(obj)

    def display_list(list):
        if not list or not render_result_image(list[0]):
            pp(list)

    def display_tuple(t):
        if not t or not render_result_image(t[-1]):
            pp(t)

    def display_dict(d):
        for value in d.values():
            if render_result_image(value):
                return
        pp(d)

    repl_image_handlers[Artist] = lambda obj: display_figure(obj.get_figure())
    repl_image_handlers[Colorbar] = lambda obj: display_figure(obj.ax.figure)
    repl_image_handlers[Container] = display_container
    repl_image_handlers[list] = display_list
    repl_image_handlers[tuple] = display_tuple
    repl_image_handlers[dict] = display_dict
except ImportError:
    pass

try:
    import PIL

    def display_pil_image(img):
        fmt = img.format.lower() if img.format else "png"
        img = img.copy()
        img.thumbnail((MAX_IMAGE_SIZE, MAX_IMAGE_SIZE))
        buffer = io.BytesIO()
        img.save(buffer, format=fmt)
        rpc.write_image(fmt, buffer.getvalue(), "PIL")

    repl_image_handlers[PIL.Image.Image] = display_pil_image
except ImportError:
    pass


def module_string_for_prompt(name):
    return name if name != '__main__' else '>>'


@defslimefun
def create_repl(_target):
    # _target is always nil
    return [swank_common.initial_module, module_string_for_prompt(swank_common.initial_module)]


def render_result_image(result):
    if result is not None:
        for type, handler in repl_image_handlers.items():
            if isinstance(result, type):
                handler(result)
                return True


@defslimefun
def listener_eval(string):
    result = python_eval(string)
    if not render_result_image(result) and result is not None:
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
