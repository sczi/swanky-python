import base64
import io

import pytest

from swanky_python import swank_repl  # noqa: F401, registers the image handlers
from swanky_python.swank_common import get_result_image

np = pytest.importorskip("numpy")
Figure = pytest.importorskip("matplotlib.figure").Figure
Line2D = pytest.importorskip("matplotlib.lines").Line2D

x = [1, 2, 3]
grid = np.arange(9.0).reshape(3, 3)


@pytest.mark.parametrize("plot", [
    lambda ax: ax.plot(x, x),
    lambda ax: ax.bar(x, x),
    lambda ax: ax.stem(x, x),
    lambda ax: ax.errorbar(x, x),
    lambda ax: ax.errorbar(x, x, yerr=1),
    lambda ax: ax.hist(x),
    lambda ax: ax.hist([x, x]),
    lambda ax: ax.pie(x),
    lambda ax: ax.boxplot(x),
    lambda ax: ax.violinplot(x),
    lambda ax: ax.streamplot(x, x, grid, grid, density=.1),
    lambda ax: ax.clabel(ax.contour(grid)),
    lambda ax: ax.figure.colorbar(ax.imshow(grid)),
])
def test_plots_are_displayed(plot, monkeypatch):
    monkeypatch.setattr(Figure, "savefig", lambda *args, **kwargs: None)  # it's slow
    assert get_result_image(plot(Figure().add_subplot())).description == "plot"


def test_plot_is_rendered():
    image = get_result_image(Figure().add_subplot().plot(x, x))
    assert base64.b64decode(image.data).startswith(b"\x89PNG")


def test_other_values_are_not_plots():
    cyclic_list, cyclic_dict = [], {}
    cyclic_list.append(cyclic_list)
    cyclic_dict["self"] = cyclic_dict
    for value in [[], (), {}, x, (1, "a"), {"a": x}, cyclic_list, cyclic_dict,
                  Figure(), Line2D(x, x)]:
        assert get_result_image(value) is None


def test_list_of_pil_images_is_not_an_image():
    Image = pytest.importorskip("PIL.Image")
    image = Image.new("RGB", (2, 2))
    assert get_result_image(image).description == "PIL"
    assert get_result_image([image, image]) is None


@pytest.mark.parametrize("format, type", [("JPEG", "jpeg"), ("BMP", "png")])
def test_pil_image_is_sent_in_a_format_emacs_displays(format, type):
    Image = pytest.importorskip("PIL.Image")
    file = io.BytesIO()
    Image.new("RGB", (2, 2)).save(file, format)
    assert get_result_image(Image.open(file)).type == type


def test_pil_image_that_cannot_be_saved_is_not_displayed():
    Image = pytest.importorskip("PIL.Image")
    assert get_result_image(Image.new("F", (2, 2))) is None
