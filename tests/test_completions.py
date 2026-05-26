import jedi
import typing

from swanky_python import completions


# test that we don't crash on https://github.com/davidhalter/jedi/issues/1990
def test_fuzzy_completions_retries_literal_property_crash(monkeypatch):
    class A:
        @property
        def value(self) -> typing.Literal['a']:
            return 'a'

    namespace = {'a': A()}
    messages = []

    def fake_get_jedi():
        return jedi.Interpreter('a.', [namespace]), [1, 2]

    monkeypatch.setattr(completions, 'get_jedi', fake_get_jedi)
    monkeypatch.setattr(completions, 'background_message', messages.append)

    names, interrupted = completions.fuzzy_completions('', '__main__')

    assert interrupted is None
    assert names == []
    assert messages == [
        'Awaiting fix for Jedi #1990: completions unavailable for this expression'
    ]
