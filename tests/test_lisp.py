import sexpdata
from swanky_python.server import swank_eval


def test_let():
    assert swank_eval(sexpdata.loads("""
    (cl:let ((q 1)
             (r 2))
        (cl:list q r))
    """)) == (1, 2)

    assert swank_eval(sexpdata.loads("""
    (cl:let (q
             (r 2))
        (cl:list q r))
    """)) == (None, 2)
