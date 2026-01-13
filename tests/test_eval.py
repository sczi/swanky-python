from swanky_python.swank_common import python_eval


def test_assignment_result():
    assert 4 == python_eval("n = 2 + 2")


f_locals = None
x = 9


def f():
    global f_locals
    x = 7
    f_locals = locals()


def test_eval_with_locals():
    f()
    assert 9 == python_eval("x", globals=globals())
    assert 7 == python_eval("x", globals=globals(), locals=f_locals)
