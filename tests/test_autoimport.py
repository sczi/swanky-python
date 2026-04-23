from swanky_python.autoimport import get_candidates


def test_autoimport():
    assert next(get_candidates('reduce'))[0] == 'functools'
