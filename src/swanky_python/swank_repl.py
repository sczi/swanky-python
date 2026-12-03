import io

from . import rpc, server, swank_common
from .swank_common import (SwankImage, defslimefun, get_result_image, pp,
                           python_eval, set_last_result, swank_image)

# max image size in pixels
MAX_IMAGE_SIZE = 800

try:
    import matplotlib
    from matplotlib.artist import Artist
    from matplotlib.colorbar import Colorbar
    from matplotlib.container import Container

    matplotlib.use("Agg")

    def display_figure(fig):
        if fig.axes:
            buffer = io.BytesIO()
            fig.savefig(buffer, format="png", bbox_inches="tight", pad_inches=0.03)
            return SwankImage('png', buffer.getvalue(), "plot")

    @swank_image(Artist)
    def display_artist(artist):
        return display_figure(artist.get_figure())

    @swank_image(Colorbar)
    def display_colorbar(colorbar):
        return display_figure(colorbar.ax.figure)

    @swank_image(list)
    def display_list(list):
        if list:
            if image := get_result_image(list[0]):
                return image

    @swank_image(tuple)
    def display_tuple(t):
        if t:
            if image := get_result_image(t[-1]):
                return image

    @swank_image(dict)
    def display_dict(d):
        for value in d.values():
            if image := get_result_image(value):
                return image

    @swank_image(Container)  # a tuple subclass, so defined after tuple to be tried first
    def display_container(obj):
        for child in obj.get_children():
            if image := get_result_image(child):
                return image
except ImportError:
    pass

try:
    import PIL

    @swank_image(PIL.Image.Image)
    def display_pil_image(img):
        fmt = img.format.lower() if img.format else "png"
        img = img.copy()
        img.thumbnail((MAX_IMAGE_SIZE, MAX_IMAGE_SIZE))
        buffer = io.BytesIO()
        img.save(buffer, format=fmt)
        return SwankImage(fmt, buffer.getvalue(), "PIL")
except ImportError:
    pass


def module_string_for_prompt(name):
    return name if name != '__main__' else '>>'


@defslimefun
def create_repl(_target):
    # _target is always nil
    return [swank_common.initial_module, module_string_for_prompt(swank_common.initial_module)]


@defslimefun
def listener_eval(string):
    result = python_eval(string)
    if image := get_result_image(result):
        rpc.write_image(image)
    elif result is not None:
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
    set_last_result(listener_saved_value)
    pp(listener_saved_value)


@defslimefun
def clear_repl_variables():
    set_last_result(None)
