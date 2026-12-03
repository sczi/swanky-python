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
    from matplotlib.streamplot import StreamplotSet

    try:
        from matplotlib.container import PieContainer
    except ImportError:
        PieContainer = tuple  # what pie returned before matplotlib 3.11

    matplotlib.use("Agg")

    def display_figure(fig):
        if fig and fig.axes:
            buffer = io.BytesIO()
            fig.savefig(buffer, format="png", bbox_inches="tight", pad_inches=0.03)
            return SwankImage('png', buffer.getvalue(), "plot")

    @swank_image(Artist)
    @swank_image(Colorbar)
    @swank_image(StreamplotSet)
    @swank_image(PieContainer)
    @swank_image(list)
    @swank_image(tuple)
    @swank_image(dict)
    def display_plot(obj, depth=3):
        """Image of the figure obj belongs to. Plotting functions mostly return plain
        lists, tuples and dicts, so look for plots inside them, up to depth levels
        deep: hist of multiple datasets returns a tuple of a list of BarContainers."""
        match obj:
            case Artist():
                return display_figure(obj.get_figure())
            case Colorbar():
                return display_figure(obj.ax.figure)
            case StreamplotSet():
                return display_figure(obj.lines.get_figure())
            case Container():  # a tuple, but its last element may be empty
                children = obj.get_children()
            case list():
                children = obj[:1]
            case tuple():
                children = obj[-1:]
            case PieContainer():  # after tuple, which it is in old versions
                children = obj.wedges
            case dict():
                children = obj.values()
            case _:
                return None
        if depth:
            for child in children:
                if image := display_plot(child, depth - 1):
                    return image
except ImportError:
    pass

try:
    import PIL

    @swank_image(PIL.Image.Image)
    def display_pil_image(img):
        # Emacs can't display every format PIL can open
        fmt = img.format if img.format in ("PNG", "JPEG", "GIF", "WEBP") else "PNG"
        img = img.copy()
        img.thumbnail((MAX_IMAGE_SIZE, MAX_IMAGE_SIZE))
        buffer = io.BytesIO()
        try:
            img.save(buffer, format=fmt)
        except OSError:  # the format doesn't support the image's mode, e.g. floats in a PNG
            return None
        return SwankImage(fmt.lower(), buffer.getvalue(), "PIL")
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
