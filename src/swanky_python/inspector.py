from bisect import bisect_left, bisect_right
from collections.abc import Sized
from dataclasses import dataclass, field
from functools import cached_property, partial
from inspect import isclass, ismodule, isroutine, signature
from typing import Any, Callable, Optional

from more_itertools import first_true
from sexpdata import Symbol

from . import rpc
from .swank_common import (AIExplanation, SwankImage, defslimefun, isdunder,
                           pydict, repr, source_location, type_name)
from .swank_help import help_name

inspector_state, inspector_history, history_ids = None, [], set()


# Views

@dataclass
class View:
    type: type
    name: str
    func: Callable
    depth: int = 0
    options: dict[str, str] = field(default_factory=dict)
    when: Optional[Callable] = None
    forward: Optional[str] = None  # name of the view to show of the object func returns
    enabled_options: set[str] = field(default_factory=set)

    def parts(self, obj):
        """Iterate over the parts of this view of obj."""
        if 'options' in signature(self.func).parameters:
            return self.func(obj, options=self.enabled_options) or ()
        return self.func(obj) or ()

    def key(self):
        return (getattr(self.type, '__module__', None), self.type.__qualname__, self.name)


views: list[View] = []  # sorted by depth
views_by_key: dict[tuple, View] = {}  # the same views, to find the one to replace
views_changed = False  # since the inspector was last rendered


def add_view(new: View):
    """Add a view, replacing any previous view with the same type and name, but
    keeping its enabled options.
    Like `add-hook` in Emacs: views are ordered by depth, and when depths are
    equal the new view goes after the old ones if depth > 0, and before otherwise."""
    global views_changed
    key = new.key()
    if old := views_by_key.get(key):
        new.enabled_options = old.enabled_options
        views.remove(old)
    views_by_key[key] = new
    insert = bisect_right if new.depth > 0 else bisect_left
    views.insert(insert(views, new.depth, key=lambda v: v.depth), new)
    views_changed = True


class _MethodView:
    """A view defined by decorating a method; registered for the class it is defined in."""

    def __init__(self, name, func, kwargs):
        self.name, self.func, self.kwargs = name, func, kwargs

    def __set_name__(self, owner, attr):
        add_view(View(owner, self.name, self.func, **self.kwargs))
        setattr(owner, attr, self.func)


def view(type_or_name, name=None, *, depth=0, options=None, when=None, forward=None):
    """Decorator defining an inspector view.

    @view(SomeType, "Name") on a function defines a view for instances of
    SomeType; @view("Name") on a method defines a view for instances of its
    class. The function takes the object and yields parts of the view:
    a str is shown as text, a SwankImage as an image, a (label, value) tuple as
    an inspectable value line, and anything else as an unlabeled value line.

    depth orders the views (between -100 and 100, lower first, see `add-hook`),
    the first applicable view is shown by default. options maps option keys to
    descriptions; if given, the function is called with options=set of
    enabled keys. when is an optional predicate on the object deciding if the
    view applies.

    forward="Other" shows the view named "Other" of another object, with that
    view's options. The function then returns the other object instead of
    yielding parts, or None to hide the view. It is called whenever the views
    of the object are listed, so it should be fast and free of side effects."""
    kwargs = dict(depth=depth, options=options or {}, when=when, forward=forward)

    def decorator(func):
        if isinstance(type_or_name, str):
            return _MethodView(type_or_name, func, kwargs)
        add_view(View(type_or_name, name, func, **kwargs))
        return func

    return decorator


@dataclass(eq=False)
class AppliedView:
    """A view of a particular object, remembering the object it forwards to."""
    view: View
    obj: Any

    @property
    def name(self):
        return self.view.name

    @cached_property
    def target(self):
        """The object the view forwards to."""
        return self.view.func(self.obj)

    def applies(self):
        view, obj = self.view, self.obj
        # not isinstance, which raises for e.g. a weakref.proxy whose object is gone
        if view.type is object and type(obj) is GlobalVariables:
            return False  # it's only a stand-in, so views of objects in general don't apply
        try:
            if not (isinstance(obj, view.type) and (view.when is None or view.when(obj))):
                return False
        except Exception:
            return False
        try:
            return view.forward is None or self.target is not None
        except Exception:
            return True  # keep a broken view listed; rendering it will show the error

    @cached_property
    def resolved(self):
        """The applied view to render for this one, after following any forwards."""
        forward = self.view.forward
        if forward is None:
            return self
        for v in views:
            if v.name == forward and (applied := AppliedView(v, self.target)).applies():
                return applied.resolved
        raise LookupError(f"{type_name(self.target)} has no {forward} view")

    def parts(self):
        return self.view.parts(self.obj)


def object_views(obj):
    """The views applied to obj that are applicable, in order, without duplicate names."""
    result = {}
    for v in views:
        if v.name not in result and (applied := AppliedView(v, obj)).applies():
            result[v.name] = applied
    return list(result.values())


# Inspector state

VARIABLES_OPTIONS = {"d": "dunder (starts with __)",
                     "f": "functions",
                     "c": "classes",
                     "C": "other callables",
                     "m": "modules"}


class GlobalVariables:
    """Stand-in object to inspect the global variables of the current module."""

    def __init__(self):
        # Looked up once, as later requests can come from buffers of other modules.
        self.globals, _ = pydict()

    @view("Variables", depth=-95, options=VARIABLES_OPTIONS)
    def variables_view(self, options):
        for key, value in self.globals.items():
            if not (key == '_'
                    or ('d' not in options and isdunder(key))
                    or ('f' not in options and isroutine(value))
                    or ('c' not in options and isclass(value))
                    or ('C' not in options and callable(value)
                        and not isroutine(value) and not isclass(value))
                    or ('m' not in options and ismodule(value))):
                yield key, value


@dataclass
class InspectorState:
    object: Any
    view: Optional[str] = None  # name of the preferred view
    previous: Optional["InspectorState"] = None
    next: Optional["InspectorState"] = None
    parts: list[Any] = field(default_factory=list)
    content: list[Any] = field(default_factory=list)
    actions: list[Callable] = field(default_factory=list)
    views: list[AppliedView] = field(default_factory=list)  # as of the last render
    current: Optional[AppliedView] = None  # the one of views that is shown
    explanation: str = ""  # by an LLM, kept until explicitly reinspected
    rendered: bool = False  # False during a render, which may be paused in the debugger

    @property
    def autorefresh(self):
        """Whether to refresh after running code. Not for an AI explanation, as that
        would ask the LLM again each time."""
        return self.current.name != "AI Explanation"

    def update_views(self):
        """Find the views applicable to the object, and the current one: the preferred
        view if it is among them, else the first."""
        global views_changed
        views_changed = False
        self.views = object_views(self.object)
        self.current = first_true(self.views, default=self.views[0],
                                  pred=lambda v: v.name == self.view)

    def title(self):
        if type(self.object) is GlobalVariables:
            return "Global Variables"
        name = type(self.object).__name__
        return f"{'an' if name[0].lower() in 'aeiou' else 'a'} {name}"

    def label_value_line(self, label, value, as_string=False):
        id = len(self.parts)

        if id == 1 and self.content:
            self.content.append('\n')
        self.parts.append(value)
        self.content.extend([f"{label} = " if label != "" else "",
                             [Symbol(":value"), str(value) if as_string else repr(value), id],
                             "\n"])

    def add_part(self, part):
        if isinstance(part, str):
            self.content.append(part)
        elif isinstance(part, SwankImage):
            self.content.append([Symbol(':image'), *part.to_emacs()])
        elif isinstance(part, AIExplanation):
            self.content.append([Symbol(':ai-explanation'), part.prompt, part.state_id,
                                 part.text, part.images])
        elif isinstance(part, tuple):
            self.label_value_line(*part)
        else:
            self.label_value_line('', part)

    def add_action(self, label, thunk):
        """Add a button labeled label that calls thunk when pressed."""
        self.content.append([Symbol(":action"), label, len(self.actions)])
        self.actions.append(thunk)

    def prepare_content(self, debug=False):
        """Render the current view, following forwards; if it raises, show the error
        instead, unless debug, then let the exception through to the debugger."""
        self.parts, self.content, self.actions = [self.object], [], []
        self.update_views()
        try:
            shown = self.current.resolved
            if isinstance(shown.obj, Sized):
                self.content.append(f"len: {len(shown.obj)}\n")
            for part in shown.parts():
                self.add_part(part)
        except Exception as e:
            if debug:
                raise
            self.content.append(f"\nError in {self.current.name} view: {e!r}\n")
            self.add_action("[Open Debugger]", lambda: self.to_elisp(debug=True))

    def prepare_range(self, start, end):
        parts = self.content[start:end]

        if end < len(self.content):
            parts.append('\n')

        return [
            parts,
            start + len(parts) if len(parts) < end - start else end + 1000,
            start,
            end,
        ]

    def views_part(self):
        """The names of the views, shown in the title, with actions to switch to them."""
        first_id = len(self.actions)
        self.actions.extend(partial(set_inspector_view, v.name) for v in self.views)
        return [Symbol(":views"), [[v.name, v is self.current, id]
                                   for id, v in enumerate(self.views, first_id)]]

    def to_elisp(self, debug=False):
        self.rendered = False
        try:
            self.prepare_content(debug)
        finally:
            self.rendered = True
        parts, *bounds = self.prepare_range(0, 500)
        return {
            "title": self.title(),
            "id": 0,
            "content": [[self.views_part(), *parts], *bounds],
        }


def reset_inspector():
    global inspector_state, inspector_history
    inspector_state = None
    inspector_history = []


def inspect_object(object):
    global inspector_state
    prev = inspector_state
    if prev:
        inspector_state = InspectorState(object, prev.view, previous=prev)
    else:
        inspector_state = InspectorState(object)

    if id(object) not in history_ids:
        inspector_history.append(object)
        history_ids.add(id(object))

    if inspector_state.previous:
        inspector_state.previous.next = inspector_state

    return inspector_state.to_elisp()


@defslimefun
def inspect_globals():
    """Inspect the global variables of the current module."""
    return inspect_object(GlobalVariables())


def options_view():
    """The view whose options apply, after following forwards, or None if that fails."""
    try:
        return inspector_state.current.resolved.view
    except Exception:
        return None  # the inspector already shows the error


@defslimefun
def set_filter_options(options):
    if view := options_view():
        # in place, as the set is shared with any redefinition of the view since the last render
        view.enabled_options.clear()
        view.enabled_options.update(options)
    return inspector_state.to_elisp()


@defslimefun("swank")
def inspector_call_nth_action(n):
    return inspector_state.actions[n]()


@defslimefun
def inspector_views():
    """List of (name, current?) for the views of the inspected object."""
    return [[v.name, v is inspector_state.current] for v in inspector_state.views]


@defslimefun
def set_inspector_view(name):
    inspector_state.view = name
    return inspector_state.to_elisp()


@defslimefun
def set_explanation(state_id, text):
    """Save the explanation of the inspected object, unless another is inspected by now."""
    if id(inspector_state) == state_id:
        inspector_state.explanation = text


@defslimefun
def inspector_view_options():
    """List of (key, description, enabled?) for the options of the current view."""
    view = options_view()
    return [[key, description, key in view.enabled_options]
            for key, description in view.options.items()] if view else []


@defslimefun
def inspector_view_source():
    """Source location of the current view."""
    return source_location(inspector_state.current.view.func)


@defslimefun
def inspectee_help_name():
    return help_name(inspector_state.object)


def refresh():
    """Refresh the inspector in Emacs. Called after running code, as when a view is
    added its class may not be fully defined yet, and when a thread pauses in the
    debugger."""
    state = inspector_state  # another thread may change it
    if state and state.rendered and (views_changed or state.autorefresh):
        rpc.inspector_reinspect(state.to_elisp())
