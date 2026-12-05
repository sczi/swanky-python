import sys
import weakref
from operator import itemgetter
from types import ModuleType

import pytest
from sexpdata import Quoted, Symbol

import swanky_python.views  # noqa: F401  registers the built-in views
from swanky_python import inspector, rpc
from swanky_python.ai import inspector_question_prompt
from swanky_python.inspector import (View, add_view, inspect_globals, inspect_object,
                                     inspector_view_options,
                                     inspector_view_source, inspector_views,
                                     reset_inspector, set_explanation,
                                     set_filter_options, set_inspector_view,
                                     view)
from swanky_python.server import swank_eval
from swanky_python.swank import (init_inspector, inspector_next, inspector_pop,
                                 inspector_reinspect)
from swanky_python.swank_common import (SwankImage, emacs_location, get_last_result,
                                        get_result_image, import_module, python_eval, recent_evals,
                                        request, result_image_handlers,
                                        source_location, swank_image)

request.module = "__main__"


@pytest.fixture(autouse=True)
def clear_enabled_options():
    yield
    for v in inspector.views:
        v.enabled_options = set()


class _AmbiguousBool:
    def __bool__(self):
        raise ValueError("ambiguous truth value")


class AmbiguousEq:
    def __eq__(self, _other):
        return _AmbiguousBool()


def test_inspect_object_handles_ambiguous_eq():
    reset_inspector()
    result = inspect_object(AmbiguousEq())
    assert isinstance(result, dict)
    assert result["title"] == "an AmbiguousEq"


def test_init_inspector_with_definition():
    reset_inspector()
    result = init_inspector(None, "swanky_python.inspector.inspect_object")
    assert result["title"] == "a function"
    assert inspector.inspector_state.object is inspect_object


def test_find_source_location_of_part():
    def location(obj):
        reset_inspector()
        inspect_object(obj)
        return swank_eval([Symbol("swank:find-source-location-for-emacs"),
                           Quoted([Symbol(":inspector"), 0])])

    assert location(inspect_object) == source_location(inspect_object)
    assert location(AmbiguousEq()) == source_location(AmbiguousEq)  # falls back to the class
    assert location(3) == [Symbol(":error"), "No source found for int"]


def test_pop_and_next():
    reset_inspector()
    for obj in (1, "two", [3]):
        inspect_object(obj)
    assert inspector_next() is None
    assert inspector_pop()["title"] == "a str"
    assert inspector_pop()["title"] == "an int"
    assert inspector_pop() is None
    assert inspector_next()["title"] == "a str"
    # inspecting another object replaces the ones that were next
    inspect_object({})
    assert inspector_next() is None
    assert inspector_pop()["title"] == "a str"
    assert inspector_next()["title"] == "a dict"


def view_names(obj):
    reset_inspector()
    inspect_object(obj)
    return [name for name, _current in inspector_views()]


class Thing:
    @view("Method")
    def method_view(self):
        yield "from method\n"


@view(Thing, "Late", depth=50)
def late_view(thing):
    yield "late\n"


@view(Thing, "Early", depth=-50)
def early_view(thing):
    yield "early\n"


@view(Thing, "Never", when=lambda thing: False)
def never_view(thing):
    yield "never\n"


def test_view_order():
    assert view_names(Thing()) == ["Early", "Method", "Late", "Raw", "Str", "Repr",
                                   "AI Explanation"]
    assert view_names(5) == ["Number", "Raw", "Str", "Repr", "AI Explanation"]
    assert view_names([1, 2]) == ["Elements", "Raw", "Str", "Repr", "AI Explanation"]


def test_method_view_keeps_method():
    assert Thing().method_view is not None
    assert list(Thing().method_view()) == ["from method\n"]


@pytest.fixture
def no_views(monkeypatch):
    """Start with no views registered, restoring them after the test."""
    monkeypatch.setattr(inspector, "views", [])
    monkeypatch.setattr(inspector, "views_by_key", {})


def add_views(type, *names_and_depths):
    """Add views to type, returning the names of all views in order."""
    for name, depth in names_and_depths:
        add_view(View(type, name, lambda obj: (), depth=depth))
    return [v.name for v in inspector.views]


def test_add_view_depth_ties(no_views):
    assert add_views(Thing, ("a", 0), ("b", 0), ("c", 10), ("d", 10)) == ["b", "a", "c", "d"]


def test_add_view_replaces_same_key(no_views):
    def redefined():
        return type("Redefined", (), {})
    add_views(redefined(), ("a", 0), ("b", 10))
    new = redefined()
    assert add_views(new, ("a", 20)) == ["b", "a"]
    assert inspector.views[-1].type is new


def test_switching_views_carries_over():
    reset_inspector()
    content = inspect_object(Thing())["content"][0]
    assert "early\n" in content
    assert "late\n" in set_inspector_view("Late")["content"][0]
    assert "late\n" in inspect_object(Thing())["content"][0]
    # Late doesn't apply to ints, fall back to the first view
    inspect_object(5)
    assert inspector_views()[0] == ["Number", True]
    assert "late\n" in inspect_object(Thing())["content"][0]


def title_views(inspected):
    """The [name, current?, action id] of each view listed in the inspector title."""
    symbol, views = inspected["content"][0][0]
    assert symbol == Symbol(":views")
    return views


def current_title_views(inspected):
    return [name for name, current, _ in title_views(inspected) if current]


def test_title_views():
    reset_inspector()
    result = inspect_object(Thing())
    assert [name for name, _, _ in title_views(result)] == view_names(Thing())
    assert current_title_views(result) == ["Early"]
    late_id = next(id for name, _, id in title_views(result) if name == "Late")
    result = swank_eval([Symbol("swank:inspector-call-nth-action"), late_id])
    assert "late\n" in result["content"][0]
    assert current_title_views(result) == ["Late"]
    # Late doesn't apply to ints, the view shown instead is the current one
    assert current_title_views(inspect_object(5)) == ["Number"]


def test_applicability_is_checked_once_per_render(no_views):
    checked = []
    add_view(View(Thing, "Costly", lambda obj: (), when=lambda obj: checked.append(obj) or True))
    reset_inspector()
    inspect_object(Thing())
    assert len(checked) == 1


def test_view_options():
    reset_inspector()
    inspect_object(Thing())
    assert inspector_view_options() == []
    set_inspector_view("Raw")
    options = inspector_view_options()
    assert ["p", "private (starts with _)", False] in options
    set_filter_options(["p"])
    assert ["p", "private (starts with _)", True] in inspector_view_options()


def enabled_options():
    return {key for key, _, enabled in inspector_view_options() if enabled}


def test_options_are_remembered_per_view(variables_module):
    inspect_globals()
    set_filter_options(["m"])
    inspect_object(object())
    assert "m" in [key for key, _, _ in inspector_view_options()]
    assert enabled_options() == set()
    set_filter_options(["p"])
    inspect_globals()
    assert enabled_options() == {"m"}
    assert shown_variables() == ["x", "module"]
    inspect_object(object())
    assert enabled_options() == {"p"}


def test_global_variables_only_have_their_own_view(variables_module):
    inspect_object(5)
    set_inspector_view("Raw")
    inspect_globals()
    assert inspector_views() == [["Variables", True]]
    # the preferred view still carries over to objects inspected from there
    inspect_object(5)
    assert ["Raw", True] in inspector_views()


def test_redefined_view_keeps_enabled_options():
    def define():
        @view(Thing, "Redefined", options={"x": "an option"})
        def redefined_view(thing, options):
            yield f"enabled: {sorted(options)}"

    define()
    try:
        reset_inspector()
        inspect_object(Thing())
        set_inspector_view("Redefined")
        set_filter_options(["x"])
        define()
        assert "enabled: ['x']" in inspector_reinspect()["content"][0]
    finally:
        redefined = next(v for v in inspector.views if v.name == "Redefined")
        inspector.views.remove(redefined)
        del inspector.views_by_key[redefined.key()]


@pytest.fixture
def refreshes(monkeypatch, no_views):
    """The contents of each refresh sent to Emacs, while inspecting a Thing."""
    sent = []
    monkeypatch.setattr(rpc, "swank_send", sent.append)
    add_views(Thing, ("First", 0))
    reset_inspector()
    inspect_object(Thing())
    yield sent
    reset_inspector()


DEFINE_VIEWS = """
from swanky_python.inspector import view

@view(Thing, "New", depth=10)
def new_view(thing):
    yield "new"

class Other:
    @view("Other")
    def other_view(self):
        yield "other"
"""


@pytest.mark.parametrize("save_result", [True, False])
def test_defining_views_refreshes_once(refreshes, save_result):
    python_eval(DEFINE_VIEWS, {"Thing": Thing, "__name__": __name__}, save_result=save_result)
    [[kind, function, parts]] = refreshes
    assert kind == Symbol(":ed-rpc-no-wait")
    assert function == Symbol("slime-py--inspector-reinspect")
    assert [name for name, _, _ in title_views(parts)] == ["First", "New"]
    assert current_title_views(parts) == ["First"]


@pytest.mark.parametrize("save_result", [True, False])
def test_evals_refresh(refreshes, save_result):
    items = [1]
    add_view(View(list, "Elements", lambda items: enumerate(items)))
    inspect_object(items)
    python_eval("items.append(2)", {"items": items, "__name__": __name__}, save_result=save_result)
    assert len(refreshes) == 1
    assert inspector.inspector_state.parts == [items, 1, 2]


def test_evals_work_while_inspecting_dead_proxy(monkeypatch):
    monkeypatch.setattr(rpc, "swank_send", lambda message: None)
    thing = Thing()
    reset_inspector()
    try:
        inspect_object(weakref.proxy(thing))
        del thing
        assert python_eval("1 + 1", {"__name__": __name__}, save_result=False) == 2
    finally:
        reset_inspector()


def test_no_refresh_of_ai_explanation(refreshes):
    add_views(Thing, ("AI Explanation", 100))
    set_inspector_view("AI Explanation")
    python_eval("1 + 1")
    assert refreshes == []


def test_no_refresh_during_render(refreshes):
    """As when stepping through a view."""
    def stepped_view(items):
        yield "before"
        inspector.refresh()
        yield "after"

    add_view(View(list, "Stepped", stepped_view))
    content = inspect_object([])["content"][0]
    assert content[-2:] == ["before", "after"]
    assert refreshes == []


def test_no_refresh_after_quitting(refreshes):
    swank_eval([Symbol("swank:quit-inspector")])
    python_eval("1 + 1")
    assert refreshes == []


def test_importing_views_refreshes(refreshes, tmp_path, monkeypatch):
    (tmp_path / "module_with_views.py").write_text("class Thing: pass\n" + DEFINE_VIEWS)
    monkeypatch.syspath_prepend(tmp_path)
    try:
        import_module("module_with_views")
    finally:
        sys.modules.pop("module_with_views", None)
    assert len(refreshes) == 1


def test_no_refresh_without_inspector(refreshes):
    reset_inspector()
    python_eval(DEFINE_VIEWS, {"Thing": Thing, "__name__": __name__})
    assert refreshes == []


@pytest.fixture
def variables_module(monkeypatch):
    """The current module, with a variable of each kind."""
    module = ModuleType("variables_module")
    vars(module).clear()
    vars(module).update(x=1, _=2, __dunder__=3, __dunder_function__=len, function=len,
                        cls=int, callable=itemgetter(0), module=sys)
    monkeypatch.setitem(sys.modules, "variables_module", module)
    monkeypatch.setattr(request, "module", "variables_module")
    reset_inspector()
    return module


def shown_variables():
    return [part.removesuffix(" = ") for part in inspector.inspector_state.content
            if isinstance(part, str) and part.endswith(" = ")]


@pytest.mark.parametrize("options, shown", [
    ("", ["x"]),
    ("d", ["x", "__dunder__"]),
    ("f", ["x", "function"]),
    ("c", ["x", "cls"]),
    ("C", ["x", "callable"]),
    ("m", ["x", "module"]),
    ("dfcCm", ["x", "__dunder__", "__dunder_function__", "function", "cls", "callable",
               "module"])])
def test_global_variables_options(variables_module, options, shown):
    inspect_globals()
    assert [key for key, _, enabled in inspector_view_options() if not enabled] == list("dfcCm")
    set_filter_options(list(options))
    assert shown_variables() == shown


def test_global_variables_stay_on_module(variables_module, monkeypatch):
    inspect_globals()
    monkeypatch.setattr(request, "module", "__main__")
    variables_module.y = 2
    set_filter_options([])
    assert shown_variables() == ["x", "y"]


def test_inspect_globals_is_not_an_eval(variables_module):
    evals, last_result = list(recent_evals), get_last_result()
    result = swank_eval([Symbol("inspector:inspect-globals")])
    assert result["title"] == "Global Variables"
    assert shown_variables() == ["x"]
    assert list(recent_evals) == evals
    assert get_last_result() is last_result


def test_view_source():
    reset_inspector()
    inspect_object(Thing())
    code = early_view.__code__
    assert inspector_view_source() == emacs_location(code.co_filename, code.co_firstlineno)
    set_inspector_view("Method")
    code = Thing.method_view.__code__
    assert inspector_view_source() == emacs_location(code.co_filename, code.co_firstlineno)


def test_str_and_repr_views():
    reset_inspector()
    inspect_object("a\nb")
    assert "a\nb" in set_inspector_view("Str")["content"][0]
    assert "'a\\nb'" in set_inspector_view("Repr")["content"][0]


class BadStr:
    def __str__(self):
        raise ValueError("bad str")


def test_failing_view_shows_error_and_debugger_action():
    reset_inspector()
    inspect_object(BadStr())
    content = set_inspector_view("Str")["content"][0]
    assert "\nError in Str view: ValueError('bad str')\n" in content
    assert [Symbol(":action"), "[Open Debugger]", 0] in content
    with pytest.raises(ValueError, match="bad str"):
        swank_eval([Symbol("swank:inspector-call-nth-action"), 0])


class Box:
    def __init__(self, content):
        self.content = content

    @view("Content", forward="Items")
    def content_view(self):
        return self.content

    @view("Broken", forward="Items", depth=10)
    def broken_view(self):
        raise ValueError("broken")


@view(Box, "Attributes", depth=20, forward="Raw")
def attributes_view(box):
    return box.content


class Crate:
    def __init__(self, box):
        self.box = box

    @view("Box", forward="Content")
    def box_view(self):
        return self.box


@pytest.mark.parametrize("obj, title", [(Box({"a": 1}), "a Box"),
                                        (Crate(Box({"a": 1})), "a Crate")])
def test_forward(obj, title):
    reset_inspector()
    result = inspect_object(obj)
    assert result["title"] == title
    assert result["content"][0][1:] == ["len: 1\n", "\n", "'a' = ", [Symbol(":value"), "1", 1],
                                        "\n"]
    assert inspector.inspector_state.parts == [obj, 1]


def test_forward_options_and_source():
    reset_inspector()
    inspect_object(Box(Thing()))
    set_inspector_view("Attributes")
    assert ["d", "dunder (starts with __)", False] in inspector_view_options()
    before = inspector.inspector_state.parts
    set_filter_options(["d"])
    assert len(inspector.inspector_state.parts) > len(before)
    code = attributes_view.__code__
    assert inspector_view_source() == emacs_location(code.co_filename, code.co_firstlineno)


def test_forward_to_none_is_hidden():
    assert view_names(Box(None)) == ["Broken", "Raw", "Str", "Repr", "AI Explanation"]
    assert view_names(Box({}))[:3] == ["Content", "Broken", "Attributes"]


@pytest.mark.parametrize("name, error", [("Content", "int has no Items view"),
                                         ("Broken", "ValueError('broken')")])
def test_forward_errors(name, error):
    reset_inspector()
    inspect_object(Box(5))
    content = set_inspector_view(name)["content"][0]
    assert f"Error in {name} view" in content[1] and error in content[1]
    assert [Symbol(":action"), "[Open Debugger]", 0] in content
    assert inspector_view_options() == []


def use_inspector_menus():
    """Make the requests of the view and options menus."""
    inspector_views()
    inspector_view_options()
    inspector_view_source()


def test_forwards_are_called_once_per_render(no_views):
    called = []

    def forward(name, result):
        return lambda obj: called.append(name) or result

    add_view(View(Crate, "Box", forward("crate", Box(5)), forward="Content"))
    add_view(View(Box, "Content", forward("box", 5), forward="Number"))
    add_view(View(Box, "Unrelated", forward("unrelated", 5), forward="Number"))
    add_view(View(int, "Number", lambda n: [f"number {n}"]))
    reset_inspector()
    assert "number 5" in inspect_object(Crate(None))["content"][0]
    use_inspector_menus()
    assert called == ["crate", "box"]


@pytest.fixture
def no_image_handlers():
    old = result_image_handlers[:]
    result_image_handlers.clear()
    yield
    result_image_handlers[:] = old


def test_image_is_rendered_once(no_image_handlers):
    rendered = []

    @swank_image(Thing)
    def render(thing):
        rendered.append(thing)
        return SwankImage("png", b"1", "plot")

    reset_inspector()
    result = inspect_object(Thing())
    assert current_title_views(result) == ["Image"]
    assert result["content"][0][-1][0] == Symbol(":image")
    use_inspector_menus()
    assert len(rendered) == 1


def test_failing_image_is_hidden(no_image_handlers):
    swank_image(Thing)(lambda thing: 1 / 0)
    assert "Image" not in view_names(Thing())


def test_image_handlers_fall_through(no_image_handlers):
    old, new = SwankImage("png", b"1", "old"), SwankImage("png", b"2", "new")

    @swank_image(list)
    def old_handler(items):
        return old if items else None

    @swank_image(list)
    def new_handler(items):
        return new if "new" in items else None

    assert get_result_image(["new"]) is new
    assert get_result_image(["other"]) is old
    assert get_result_image([]) is None


def test_image_method(no_image_handlers):
    def define(image):
        class Picture:
            @swank_image
            def draw(self):
                return image

        return Picture

    old, new = SwankImage("png", b"1", "old"), SwankImage("png", b"2", "new")
    assert get_result_image(define(old)()) is old
    picture = define(new)()
    assert get_result_image(picture) is picture.draw() is new
    assert len(result_image_handlers) == 1  # redefining replaces the old handler
    assert get_result_image("not a picture") is None


def test_set_options_of_view_redefined_since_render(no_views):
    def define():
        add_view(View(Thing, "Options", lambda thing, options: [f"enabled: {sorted(options)}"],
                      options={"x": "an option"}))

    define()
    reset_inspector()
    inspect_object(Thing())
    define()
    assert "enabled: ['x']" in set_filter_options(["x"])["content"][0]


def explanation(inspected):
    """The (prompt, state_id, text, images) of the AI explanation in the inspector contents."""
    symbol, *args = inspected["content"][0][-1]
    assert symbol == Symbol(":ai-explanation")
    return args


def test_ai_explanation_view():
    reset_inspector()
    inspect_object({"answer": 42})
    prompt, state_id, text, images = explanation(set_inspector_view("AI Explanation"))
    assert "Type: builtins.dict" in prompt
    assert "'answer' = 42" in prompt
    assert text == ""
    assert images == []
    set_explanation(state_id, "A dict.")
    assert explanation(set_inspector_view("AI Explanation")) == ["", state_id, "A dict.", []]
    # another object isn't explained yet, and a late answer for the first is ignored
    other_id = explanation(inspect_object(5))[1]
    set_explanation(state_id, "Late")
    assert inspector.inspector_state.explanation == ""
    assert other_id != state_id
    # going back keeps the explanation, reinspecting asks for a new one
    assert explanation(inspector_pop())[2] == "A dict."
    prompt, _, text, _ = explanation(inspector_reinspect())
    assert prompt and text == ""


def test_inspector_question_prompt():
    reset_inspector()
    inspect_object({"answer": 42})
    recent_evals.append("compute_answer()")
    prompt, images = inspector_question_prompt("Why 42?")
    assert images == []
    assert prompt.startswith("Why 42?\n")
    assert "'answer' = 42" in prompt
    assert "compute_answer()" in prompt
    assert "Explanation of the object" not in prompt
    set_explanation(id(inspector.inspector_state), "The answer to everything.")
    assert "The answer to everything." in inspector_question_prompt("Why 42?")[0]
