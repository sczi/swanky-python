import jedi

from swanky_python import swank, swank_common
from swanky_python.swank_common import jedi_location, request

source = """\
def outer():
    def inner(a, b=1):
        pass
    inner(
"""


def test_operator_arglist_of_nested_def(monkeypatch):
    def fake_get_jedi(step_off_paren=True):
        return jedi.Script(source), jedi_location(source, source.index('inner(\n') + 6)

    monkeypatch.setattr(swank, 'get_jedi', fake_get_jedi)
    monkeypatch.setattr(swank_common, 'emacs_buffer',
                        lambda: (source.index('inner(\n'), source, '/nonexistent/source.py'))
    request.module = '__main__'

    assert swank.operator_arglist('inner', None) == 'inner(a, b=1)'
    assert swank.operator_arglist('other', None) is None
    assert swank.autodoc(None) == ['inner(===> a <===, b=1)', True]
