from swanky_python import swank_common
from swanky_python.swank_common import python_eval

swank_common.module = "__main__"


def test_reload_function():
    swank_common.module = "__main__"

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

    swank_common.module = __name__
    python_eval("""
def foo():
    return "version2"
    """)
    swank_common.module = "__main__"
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
