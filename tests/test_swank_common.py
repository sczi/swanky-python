import functools

from swanky_python.swank_common import safe_signature


def test_safe_signature_handles_cached_property():
    class Example:
        @functools.cached_property
        def value(self):
            return 1

    assert safe_signature(Example.__dict__['value']) is None
