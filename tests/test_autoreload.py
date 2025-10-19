from swanky_python.swank_common import python_eval, request

request.module = "__main__"


def test_reload_function():
    request.module = "__main__"

    python_eval("""
def foo():
    return "version1"
    """)
    python_eval("f = foo")
    assert "version1" == python_eval("f()")

    python_eval("""
def foo():
    return "version2"
    """)
    assert "version2" == python_eval("f()")


def foo():
    return "version1"


def test_reload_imported_function():
    python_eval(f"from {__name__} import foo")
    assert "version1" == python_eval("foo()")

    request.module = __name__
    python_eval("""
def foo():
    return "version2"
    """)
    request.module = "__main__"
    assert "version2" == python_eval("foo()")


def test_reload_class():
    python_eval("""
class Foo:
    def foo(self):
        return "version1"
    """)
    python_eval("f = Foo()")
    assert "version1" == python_eval("f.foo()")

    python_eval("""
class Foo:
    def foo(self):
        return "version2"
    """)
    assert "version2" == python_eval("f.foo()")


def test_reloaded_function_freevars_changed():
    """Implemented in 5301515, see also https://github.com/ipython/ipython/issues/14958"""
    python_eval("""
def decorate(func):
    free_var_x = "x"
    free_var_y = "y"

    def wrapper(*args, **kwargs):
        func(*args, **kwargs)
        return free_var_x, free_var_y
    return wrapper


@decorate
def f():
    return "v1"
    """)
    assert ("x", "y") == python_eval("f()")

    python_eval("""
def decorate(func):
    free_var_x = "x"
    free_var_y = "y"
    free_var_z = "z"

    def wrapper(*args, **kwargs):
        func(*args, **kwargs)
        return free_var_x, free_var_y, free_var_z
    return wrapper


@decorate
def f():
    return "v2"
    """)
    assert ("x", "y", "z") == python_eval("f()")
