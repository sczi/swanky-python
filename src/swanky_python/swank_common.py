import ast
import base64
import contextlib
import importlib
import importlib.util
import inspect
import io
import linecache
import logging
import os
import pkgutil
import re
import reprlib
import sys
import threading
import warnings
from collections import deque, namedtuple
from contextlib import contextmanager
from dataclasses import dataclass, field
from functools import lru_cache, reduce, wraps
from io import StringIO
from itertools import takewhile
from pathlib import PosixPath
from queue import Queue
from types import CodeType, FrameType
from typing import Any, Literal

import jedi
import sexpdata
from jedi.api.interpreter import MixedModuleContext
from jedi.file_io import KnownContentFileIO
from jedi.inference.context import AbstractContext
from jedi.inference.value import ModuleValue
from sexpdata import Symbol

from .IPython import autoreload

jedi.settings.case_insensitive_completion = False

_missing = object()


@contextmanager
def _reentrant_predefine_names(self, flow_scope, dct):
    """Fix for jedi's predefine_names: jedi can re-enter it for the same
    flow_scope (e.g. an augmented assignment in a for loop whose RHS triggers a
    dynamic param lookup that reaches the same statement). Jedi's version then
    deletes the key twice and raises KeyError. Restore the previous value instead.

    remove when fixed in jedi:
    https://github.com/davidhalter/jedi/issues/2134
    """
    predefined = self.predefined_names
    old = predefined.get(flow_scope, _missing)
    predefined[flow_scope] = dct
    try:
        yield
    finally:
        if old is _missing:
            predefined.pop(flow_scope, None)
        else:
            predefined[flow_scope] = old


AbstractContext.predefine_names = _reentrant_predefine_names
presentations: list[Any] = []
last_result = None
jedi_lock = threading.Lock()

swank_environment: dict[Symbol, Any] = {}
swank_macros: set[Symbol] = set()


class Request(threading.local):
    """The current swank request. `is_ai_request` is whether it's from an LLM:
    Emacs reloading code it edited, or its execute_python. These don't prompt,
    open the debugger, or save their result, and return errors as aborts."""
    is_ai_request = False


request = Request()
connection = initial_module = event_loop = None

# list of pattern, Queue
# where the next received message matching pattern is sent to the queue,
# or None if Emacs disconnects first
waiting_events = []
waiting_lock = threading.Lock()

repl_source: list[str] = []

# code the user recently evaluated, from the repl or files
recent_evals: deque[str] = deque(maxlen=10)

# (class, function returning a SwankImage or None for its instances), newest first
result_image_handlers = []

try:
    from IPython import get_ipython
    ipython = get_ipython()
except ImportError:
    ipython = None


class SwankImage:
    def __init__(self, type: Literal['png', 'jpeg', 'svg'], data: bytes,
                 description: str = "Swank Image"):
        self.type = type
        self.data = base64.b64encode(data).decode()
        self.description = description

    def to_emacs(self):
        """Return the image in the format Emacs expects.

        The result is a list containing a dict with the image type and data,
        followed by the description string.
        """
        return [[{'type': Symbol(self.type),
                  'data': self.data}],
                self.description]


@dataclass
class AIExplanation:
    """Inspector part showing markdown `text`, or if empty the answer of an LLM to
    `prompt` with base64 encoded `images` attached, which Emacs then saves with
    `inspector.set_explanation`."""
    prompt: str
    state_id: int
    text: str = ""
    images: list[str] = field(default_factory=list)


@dataclass
class Backtrace:
    exception: Exception
    frames: list[FrameType]
    id: int
    chained: list[BaseException] | None
    # names by frame number, in the order listed in Emacs, which refers to them by index
    shown_locals: dict[int, list[str]] = field(default_factory=dict)


# mapping of thread id to backtrace info
backtraces: dict[int, Backtrace] = {}


def sldb_frame(frame_id):
    """Frame number `frame_id` in the sldb buffer of the current request."""
    try:
        return backtraces[request.thread].frames[frame_id]
    except (KeyError, IndexError):
        raise Abort("frame is gone")


def sldb_local(frame_id, index):
    """Value of the local variable listed at `index` in frame number `frame_id`."""
    frame = sldb_frame(frame_id)
    name = backtraces[request.thread].shown_locals[frame_id][index]
    try:
        return frame.f_locals[name]
    except KeyError:
        raise Abort(f"variable {name} is gone")


repr = reprlib.Repr(maxlevel=3, maxtuple=10, maxlist=10, maxarray=10,
                    maxdict=10, maxset=10, maxfrozenset=10, maxdeque=10,
                    maxstring=200, maxlong=100, maxother=500).repr


def safe_str(obj):
    try:
        return str(obj)
    except Exception:
        return repr(obj)


def _docstring_signature(obj):
    """Signatures in the leading lines of a builtin's docstring, without the
    name: '(x, [base=math.e])' for math.log, one line per overload for min."""
    name, doc = getattr(obj, '__name__', None), getattr(obj, '__doc__', None)
    if not (isinstance(name, str) and isinstance(doc, str)):
        return None
    lines = takewhile(lambda line: line.startswith(name + '('), doc.splitlines())
    return '\n'.join(line.removeprefix(name) for line in lines) or None


def safe_signature(obj):
    try:
        return str(inspect.signature(obj))
    except (TypeError, ValueError):
        return getattr(obj, '__text_signature__', None) or _docstring_signature(obj)


def is_connected():
    """Return True if there is an active swank connection."""
    return connection and not connection._closed


def lisp_name(func, package=None):
    name = func.__name__
    if name.startswith('_'):
        name = ':' + name[1:]
    if package is None:
        package = func.__module__.removeprefix(__package__ + '.')
    name = package + ':' + name
    return Symbol(name.replace('_', '-'))


def pyname(name):
    """Converts lisp kebab-case to python snake_case."""
    return name.replace('-', '_')


def jedilock(func):
    """Jedi is not thread safe, so hold a lock to only run one jedi using function
    at a time."""
    @wraps(func)
    def wrapper(*args, **kwargs):
        with jedi_lock:
            return func(*args, **kwargs)
    return wrapper


def defslimefun(package_or_fullname_or_func):
    """Decorator to register function in swank's lisp environment."""
    package = None
    fullname = None

    def register_slime_fun(func):
        nonlocal fullname
        if fullname is None:
            fullname = lisp_name(func, package=package)
        swank_environment[fullname] = func
        return func

    if isinstance(package_or_fullname_or_func, str):
        if ':' in package_or_fullname_or_func:
            fullname = Symbol(package_or_fullname_or_func)
        else:
            package = package_or_fullname_or_func
        return register_slime_fun
    else:
        return register_slime_fun(package_or_fullname_or_func)


def defslimemacro(package_or_fullname_or_func):
    """Decorator to register macro in swank's lisp environment."""
    package = None
    fullname = None

    def register_slime_fun(func):
        nonlocal fullname
        if fullname is None:
            fullname = lisp_name(func, package=package)
        swank_environment[fullname] = func
        swank_macros.add(fullname)
        return func

    if isinstance(package_or_fullname_or_func, str):
        if ':' in package_or_fullname_or_func:
            fullname = Symbol(package_or_fullname_or_func)
        else:
            package = package_or_fullname_or_func
        return register_slime_fun
    else:
        return register_slime_fun(package_or_fullname_or_func)


def format_type(t):
    if isinstance(t, type):
        mod = safe_module_name(t)
        if mod in (None, 'builtins', request.module):
            return t.__qualname__
        else:
            return mod + '.' + t.__qualname__
    else:
        return str(t)


def safe_module_name(obj):
    """For some classes, ie _ObjectProxyMetaType,
    __module__ is not a str, but a property.

    Returns:
    A string, or None if unable to resolve."""
    mod = getattr(obj, '__module__', None)
    if isinstance(mod, str):
        return mod

    getter = getattr(mod, 'fget', None)
    getter_module = getattr(getter, '__module__', None)
    if isinstance(getter_module, str):
        return getter_module

    return None


def isdunder(name):
    return name.startswith('__') and name.endswith('__')


@defslimefun
def type_name(obj):
    return format_type(type(obj))


def current_thread_id():
    return threading.get_native_id()


def swank_recv():
    if is_connected():
        if length := connection.recv(6):
            length = int(length.decode(), 16)
            msg = connection.recv(length).decode()
            return sexpdata.loads(msg)


def msg_matches(msg, pattern):
    if isinstance(pattern, list):
        if len(pattern) == 0:
            return True

        first, *rest = pattern
        return msg_matches(msg[0], first) and msg_matches(msg[1:], rest)
    elif pattern == Any:
        return True
    else:
        return msg == pattern


def send_and_wait(msg, pattern):
    """Send `msg` to Emacs and return the next message received matching
    `pattern`. It waits for the reply before sending, so as not to miss a quick one.
    Raise Abort if Emacs isn't connected, or disconnects before replying."""
    q = Queue()
    waiting = (pattern, q)
    with waiting_lock:
        if not is_connected():
            raise Abort("not connected to Emacs")
        waiting_events.append(waiting)
    try:
        swank_send(msg)
    except BaseException:
        with waiting_lock, contextlib.suppress(ValueError):  # unless disconnect() got it
            waiting_events.remove(waiting)
        raise
    if (reply := q.get()) is None:
        raise Abort("disconnected from Emacs")
    return reply


def disconnect():
    """Close the connection to Emacs, and wake everyone waiting on a reply from it."""
    with waiting_lock:
        if connection:
            connection.close()
        for _, q in waiting_events:
            q.put(None)
        waiting_events.clear()


send_lock = threading.Lock()


def swank_send(response):
    if is_connected():
        encoded = sexpdata.dumps(response).encode()
        with send_lock:
            connection.sendall(f"{len(encoded):06x}".encode())
            connection.sendall(encoded)


def swank_write_string(string, target=Symbol(':repl-result'), thread=None):
    msg = [Symbol(':write-string'), string, target, thread]
    if thread:
        with contextlib.suppress(Abort):  # disconnected, so the output has nowhere to go
            send_and_wait(msg, [Symbol(':write-done'), current_thread_id()])
    else:
        swank_send(msg)


def _relative_module_name(filename, root):
    """Dotted module name of `filename` relative to directory `root`, or None."""
    rel = os.path.relpath(filename, root)
    if rel.startswith('..') or not rel.endswith('.py'):
        return None
    parts = rel.removesuffix('.py').split(os.sep)
    if parts[-1] == '__init__':
        parts.pop()
    if parts and all(part.isidentifier() for part in parts):
        return '.'.join(parts)
    return None


def _spec_origin_matches(name, filename):
    """Whether `import name` would load `filename`."""
    try:
        spec = importlib.util.find_spec(name)
    except Exception:
        return False
    return bool(spec and spec.origin
                and os.path.realpath(spec.origin) == filename)


def _file_id(path):
    """Identifies the file at path; much faster than finding its realpath."""
    try:
        stat = os.stat(path)
        return stat.st_dev, stat.st_ino
    except OSError:  # e.g. the file was deleted
        return os.path.realpath(path)


def _loaded_elsewhere(filename):
    """(name, file) of a loaded module whose dotted name matches the end of
    `filename`'s path but lives elsewhere, e.g. a non-editable install of the
    package being edited."""
    matches = []
    for name, module in list(sys.modules.items()):
        if not (file := getattr(module, '__file__', None)):
            continue
        tail = os.sep + name.replace('.', os.sep)
        tail += os.sep + '__init__.py' if file.endswith('__init__.py') else '.py'
        if filename.endswith(tail) and file.endswith(tail):
            matches.append((name, file))
    return max(matches, key=lambda match: match[0].count('.'), default=None)


def _not_importable_reason(filename, roots, candidates):
    """Why no name in `candidates`, relative to `roots`, imports `filename`."""
    if not filename.endswith('.py'):
        return "not a .py file"
    if candidates:  # importable names exist, but they load another file
        name = max(candidates, key=lambda name: name.count('.'))
        try:
            origin = importlib.util.find_spec(name).origin
        except Exception:
            origin = None
        return (f"import {name} loads {origin} instead" if origin
                else f"import {name} doesn't load it")
    containing = [root for root in roots
                  if not os.path.relpath(filename, root).startswith('..')]
    if not containing:
        if loaded := _loaded_elsewhere(filename):
            name, file = loaded
            return f"{name} is loaded from {file}, not this file"
        return f"{os.path.dirname(filename)} isn't on sys.path"
    rel = os.path.relpath(filename, max(containing, key=len))
    for part in rel.split(os.sep):
        name = part.removesuffix('.py')
        if not name.isidentifier():
            fixed = re.sub(r'\W', '_', name)
            hint = (f"; rename it to {part.replace(name, fixed, 1)}"
                    if fixed.isidentifier() else "")
            return f"{name!r} isn't a valid Python identifier{hint}"
    return "it isn't importable"


def filename_to_module_name(filename, ask=True):
    """Find name of python module for a filename, asking to add a test directory
    to sys.path if it isn't importable, unless not `ask`.

    The same file can be importable under several names, e.g. `pkg.mod` and
    `mod` when the cwd is inside pkg (the cwd is on sys.path as ''). Prefer an
    already loaded module for the file, then the name whose top-level package
    is already loaded, then the most specific name (keeping package context so
    relative imports work)."""
    filename = os.path.realpath(filename)
    file_id = _file_id(filename)
    base = os.path.basename(filename)

    # comparing basenames first avoids stat-ing every module; symlinks (e.g.
    # nix and guix environments) keep the basename of the file they point to
    loaded = [name for name, module in list(sys.modules.items())
              if (file := getattr(module, '__file__', None))
              and os.path.basename(file) == base
              and _file_id(file) == file_id
              and os.path.realpath(file) == filename]  # not just a hardlink
    if loaded:
        return max(loaded, key=lambda name: name.count('.'))

    # empty string in sys.path means current directory; the import
    # system ignores non-str entries (bytes are allowed but skipped)
    roots = {os.path.realpath(path or os.getcwd()) for path in sys.path
             if isinstance(path, str)}
    candidates = {name for root in roots
                  if (name := _relative_module_name(filename, root))}
    for name in sorted(candidates,
                       key=lambda name: (name.split('.')[0] in sys.modules,
                                         name.count('.')),
                       reverse=True):
        if _spec_origin_matches(name, filename):
            return name

    from .rpc import y_or_n_p
    directory = os.path.dirname(filename)
    if ask and '/test' in directory and y_or_n_p(f"add {directory} to sys.path?"):
        sys.path.append(directory)
        importlib.invalidate_caches()
        return _relative_module_name(filename, directory)
    raise Abort(f"can't import {filename}: "
                f"{_not_importable_reason(filename, roots, candidates)}")


def pydict():
    """Return the __dict__ of attributes for the current module, asking to load
    it if needed."""
    if '/' in request.module:  # a file handle_msg couldn't resolve silently
        request.module = filename_to_module_name(request.module)
    try:
        if m := re.fullmatch(r".+ \[frame (\d+) in thread (\d+)\]", request.module):
            frame = backtraces[int(m[2])].frames[int(m[1])]
            return [frame.f_globals, frame.f_locals]
        elif m := re.fullmatch(r"OpenCode \[(\w+)\]", request.module):
            from . import mcp_server
            return [mcp_server._globals_for_session(m[1]), None]
        elif request.module in sys.modules:
            return [sys.modules[request.module].__dict__, None]
    except KeyError:
        raise Abort(f"module not found: {request.module}")
    from .rpc import y_or_n_p
    if not y_or_n_p(f"load module {request.module}?"):
        raise Abort(f"module not loaded: {request.module}")
    import_module(request.module)
    return [sys.modules[request.module].__dict__, None]


@dataclass
class Abort(Exception):
    msg: str


def _pp(object):
    """Print a single object as a presentation."""
    presentation_id = len(presentations)
    presentations.append(object)
    swank_send([Symbol(':presentation-start'),
                presentation_id,
                Symbol(':repl-result')])
    swank_write_string(repr(object))
    swank_send([Symbol(':presentation-end'),
                presentation_id,
                Symbol(':repl-result')])


def pp(*args):
    """Prints args as presentations to emacs repl. If multiple args are given
    the first is printed as a descriptive label. If a single object is passed,
    returns that object."""

    args = list(args)
    if len(args) > 1:
        swank_write_string(args.pop(0) + ': ')

    for i, object in enumerate(args):
        if i > 0:
            swank_write_string(', ')
        _pp(object)

    swank_write_string('\n')
    if len(args) == 1:
        return args[0]


def get_repl_source(filename):
    if isinstance(filename, str):
        if m := re.fullmatch(r"<repl source #(\d+)>", filename):
            return repl_source[int(m[1])]


def cache_source(filename, text):
    """Make linecache serve `text` for `filename` until the file changes on disk."""
    try:
        stat = os.stat(filename)
        size, mtime = stat.st_size, stat.st_mtime
    except OSError:  # repl source, or a new file that was never saved
        size, mtime = len(text), None
    # unlike splitlines, readlines doesn't also split at form feeds
    linecache.cache[filename] = (size, mtime, StringIO(text).readlines(), filename)


def source_lines(filename, module_globals=None):
    """Lines of repl source or a file, as of its last eval if it's unsaved since."""
    filename = os.fspath(filename)
    if source := get_repl_source(filename):
        return StringIO(source).readlines()
    if linecache.cache.get(filename, ())[1:2] == (None,) and os.path.exists(filename):
        del linecache.cache[filename]  # from cache_source, before it was first saved
    linecache.checkcache(filename)
    lines = linecache.getlines(filename, module_globals)
    if not lines or filename.startswith('<'):  # Emacs can't visit e.g. <string>
        raise OSError(f"No source for {filename}")
    return lines


def code_objects(code):
    """`code` and all code nested in it."""
    yield code
    for const in code.co_consts:
        if isinstance(const, CodeType):
            yield from code_objects(const)


@lru_cache(maxsize=4)
def compile_source(source):
    """Module code for `source`, just to look at its line numbers."""
    with warnings.catch_warnings(action='ignore'):
        return compile(source, '<current source>', 'exec')


def compiled_at(obj):
    """Qualified name of `obj`, and the line it started at when it was compiled."""
    if inspect.ismodule(obj):
        return '<module>', 1
    if inspect.isclass(obj):
        return obj.__qualname__, vars(obj)['__firstlineno__']
    for attr in '__func__', '__code__', 'tb_frame', 'f_code':
        obj = getattr(obj, attr, obj)
    if obj.co_name == '<module>':
        return '<module>', 1
    return getattr(obj, 'co_qualname', None), obj.co_firstlineno  # pydumpling saves no qualname


def lines_moved(obj, lines):
    """How many lines down `obj` is in the file's current `lines` from where it was compiled.
    Evaling an edited function doesn't update the line numbers of those below it."""
    qualname, first = compiled_at(obj)
    try:
        module = compile_source(''.join(lines))
    except (SyntaxError, ValueError):
        return 0
    match [code for code in code_objects(module) if code.co_qualname == qualname]:
        case [current]:
            return compiled_at(current)[1] - first
    return 0  # gone, or ambiguous like the getter and setter of a property


def find_source(obj):
    """Where `obj` is defined now: (filename, lines of the file, first, last line number)."""
    obj = inspect.unwrap(obj)
    filename = inspect.getsourcefile(obj) or inspect.getfile(obj)
    qualname, first = compiled_at(obj)
    if filename.startswith('<'):  # e.g. repl source, which doesn't change
        lines, _ = inspect.findsource(obj)
    else:
        module = inspect.getmodule(obj, filename)
        lines = source_lines(filename, module and vars(module))
        first += lines_moved(obj, lines)
    if qualname == '<module>':
        return filename, lines, 1, len(lines)
    block = inspect.getblock(lines[first - 1:])
    if not block:
        raise OSError(f"{qualname} is no longer in {filename}")
    return filename, lines, first, first + len(block) - 1


class RedirectedIO(io.StringIO):
    def send(self):
        """Send the output so far to Emacs."""
        if output := self.getvalue():
            self.seek(0)
            self.truncate()
            swank_write_string(output, None, current_thread_id())


def flush_output():
    if isinstance(sys.stdout, RedirectedIO):
        sys.stdout.send()


@contextmanager
def redirect_io():
    """Redirect stdout and stderr to swank_write_string."""
    with RedirectedIO() as out:
        try:
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
                yield
        finally:
            out.send()


def import_module(module):
    importlib.invalidate_caches()
    with redirect_io():
        importlib.import_module(module)

    from . import inspector
    inspector.refresh()


def get_last_result():
    if ipython:
        return ipython.displayhook._
    else:
        return last_result


def set_last_result(result):
    global last_result
    if ipython:
        ipython.displayhook.update_user_ns(result)
    else:
        last_result = result


def python_eval(string, globals=None, locals=None, *, filename=None,
                first_line=1, save_result=True, record=True, capture_output=False):
    """Eval `string`. If `filename` is given, `string` is the part of that file
    starting at line `first_line`, so code locations refer to the file.
    `record` is whether to add it to `recent_evals`."""
    string = re.sub(r"#.\(swank:lookup-presented-object-or-lose (\d+).\)",
                    r"__swank_presentations__[\1]",
                    string)
    if not globals:
        globals, locals = pydict()
    if locals is None:
        locals = globals
    globals['__swank_presentations__'] = presentations
    if save_result and (not ipython
                        or request.module != ipython.user_module.__name__):
        globals['_'] = get_last_result()

    autoreload.autoreload_setup(globals)
    logging.info("evaling: %s", string)
    # save_result is off for evals and edits by an LLM
    if save_result and record and string.strip() != "_":
        recent_evals.append(string)

    if not filename:
        filename = f"<repl source #{len(repl_source)}>"
        repl_source.append(string)
        cache_source(filename, string)

    # Padding with blank lines, rather than ast.increment_lineno, also gives
    # syntax errors the right line number.
    parsed = ast.parse("\n" * (first_line - 1) + string, filename)
    has_result = False
    if body := parsed.body:
        result_var = ast.Name(id='__swanky_result', ctx=ast.Store())
        ast.copy_location(result_var, body[-1])
        match body[-1]:
            case ast.Expr():
                has_result = True
                assign_result = ast.Assign(targets=[result_var], value=body[-1].value)
                ast.copy_location(assign_result, body[-1])
                body[-1] = assign_result
            case ast.Assign(targets):
                has_result = True
                targets.append(result_var)
        if has_result:
            global_decl = ast.Global(names=["__swanky_result"])
            ast.copy_location(global_decl, body[-1])
            body.insert(-1, global_decl)  # not first, where __future__ imports have to be

    source = compile(parsed, filename, 'exec')
    if capture_output:
        output = io.StringIO()
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
            exec(source, globals, locals)
    else:
        with redirect_io():
            exec(source, globals, locals)

    result = globals.pop('__swanky_result') if has_result else None
    if save_result:
        if result is not None:
            set_last_result(result)

    # autoreload
    autoreload.autoreload(globals)

    from . import inspector
    inspector.refresh()
    if capture_output:
        return output.getvalue(), result
    else:
        return result


def _keyword_list(*strings):
    return [Symbol(':' + s) for s in strings]


class Cons(namedtuple('Cons', 'car cdr')):
    pass


@sexpdata.tosexp.register(Cons)
def _(obj, **kwds):
    return '({0} . {1})'.format(sexpdata.tosexp(obj.car, **kwds),
                                sexpdata.tosexp(obj.cdr, **kwds))


@sexpdata.tosexp.register(PosixPath)
def _(obj, **kwds):
    return sexpdata.tosexp(str(obj))


def dict_to_alist(d):
    return [Cons(Symbol(':' + key), value) for key, value in d.items()]


def jedi_location(string, position):
    """Returns [line, col] for the position in string.
    Line is 1-based on col zero based, as jedi expects."""
    substr = string[:position]
    line = 1 + substr.count('\n')
    if line == 1:
        return [line, position]
    else:
        return [line, position - substr.rindex('\n') - 1]


def has_crlf(filename):
    try:
        with open(filename, 'rb') as f:
            return f.readline().endswith(b'\r\n')
    except OSError:  # e.g. repl source
        return False


def emacs_position(filename, line, col=0):
    """Returns the position SLIME expects for a given file, line, and column in characters.
    That is a 1-based offset in UTF-8 bytes, counting both characters of a CRLF."""
    lines, before = source_lines(filename), max(line - 1, 0)
    text = ''.join(lines[:before]) + ''.join(lines[before:line])[:col]
    return len(text.encode()) + 1 + (before if has_crlf(filename) else 0)


def emacs_location(filename, line, col=0, end_line=None, end_col=None):
    position = emacs_position(filename, line, col)

    if repl_source := get_repl_source(filename):
        location = [Symbol(':location'),
                    {'source-form': repl_source},
                    {'position': position}]
    else:
        location = [Symbol(':location'),
                    {'file': filename},
                    {'position': position}]

    if end_line:
        location.append({'end-position': emacs_position(filename, end_line, end_col)})
    else:
        location.append(None)

    return location


def source_location(object):
    """Emacs source location where object is defined, or None."""
    try:
        file = inspect.getfile(object)
        if get_repl_source(file):
            line = object.__code__.co_firstlineno
        else:
            file, _, line, _ = find_source(object)
        return emacs_location(file, line)
    except (TypeError, OSError, AttributeError, KeyError):  # e.g. a compiled extension module
        return None


def emacs_buffer():
    """(position, content, filename) of point in the active file or repl input."""
    from .rpc import emacs_position_content_filename

    if response := emacs_position_content_filename():
        return response
    raise Abort("couldn't get buffer contents, active buffer isn't python?")


def get_jedi(step_off_paren=True):
    """Returns a jedi Script or Interpreter for the active file or repl input,
    and the position of point. With `step_off_paren`, point in `f(|)` is moved
    onto `f`, for looking up names; signatures need it left inside the call."""
    assert jedi_lock.locked(), "get_jedi() without @jedilock held"
    return make_jedi(*emacs_buffer(), step_off_paren)


def make_jedi(position, content, filename, step_off_paren=True):
    """Like get_jedi, for the given buffer contents."""
    if step_off_paren and 0 < position < len(content) and content[position] == ')':
        position -= 1
    position = jedi_location(content, position)
    if not filename:
        namespaces = [namespace for namespace in pydict() if namespace]
        return jedi.Interpreter(content, namespaces), position
    module = sys.modules.get(request.module)
    if module is None:  # not loaded, so there are no live values to use
        return jedi.Script(content, path=filename), position
    return ModuleInterpreter(content, module, filename), position


class ModuleInterpreter(jedi.Interpreter):
    """A jedi Interpreter for the source of a loaded module, using its live
    globals for names the source alone can't infer. Interpreter is made for
    repl input, so unlike Script it names the code's module __main__, defaults
    to the cwd's project, and turns off dynamic params, which jedi_retrying
    controls through settings; this makes it like Script in those."""

    def __init__(self, content, module, filename):
        self.module = module
        super().__init__(content, [vars(module)], path=filename,
                         project=jedi.get_default_project(os.path.dirname(filename)))
        self._inference_state.do_dynamic_params_search = jedi.settings.dynamic_params

    @jedi.cache.memoize_method
    def _get_module_context(self):
        names = tuple(self.module.__name__.split('.'))
        tree_module = ModuleValue(self._inference_state, self._module_node,
                                  file_io=KnownContentFileIO(self.path, self._code),
                                  string_names=names, code_lines=self._code_lines,
                                  is_package=hasattr(self.module, '__path__'))
        return MixedModuleContext(tree_module, self.namespaces)


def resolve_object_path(full_name):
    """Resolve a name that may be a method on a object inside a module."""
    parts = full_name.split(".")
    for cut in range(len(parts), 0, -1):
        try:
            base = pkgutil.resolve_name(".".join(parts[:cut]))
            return reduce(getattr, parts[cut:], base), full_name
        except Exception:
            continue
    return None, None


def resolve_qualified_name(name):
    """(object, full_name) for name, absolute or relative to the current module
    or builtins, without asking jedi."""
    for mod in ('', request.module + '.', 'builtins.'):
        obj, full_name = resolve_object_path(mod + name)
        if obj is not None:
            return obj, full_name
    return None, None


@defslimefun
@jedilock
def resolve_name(name):
    """Try to return (object, full_name) for partially or fully qualified name."""
    obj, full_name = resolve_qualified_name(name)
    if obj is not None:
        return obj, full_name

    def resolve_inferred(j, location):
        for name in j.infer(*location):
            if name.full_name:  # a nested def has no importable path
                obj, full_name = resolve_object_path(name.full_name)
                if obj is not None:
                    return obj, full_name

    try:
        return jedi_retrying(resolve_inferred) or (None, None)
    except ValueError:  # point outside the code
        return None, None


def jedi_retrying(query, step_off_paren=True):
    """query(jedi, position) for the active buffer, as with get_jedi. Dynamic
    inference, following list appends and the arguments passed at every call
    site, can take seconds and is rarely needed, so first try without it,
    then with it if that found nothing."""
    assert jedi_lock.locked(), "jedi_retrying() without @jedilock held"
    buffer = emacs_buffer()
    for dynamic in (False, True):
        with jedi_settings(dynamic_array_additions=dynamic, dynamic_params=dynamic):
            if result := query(*make_jedi(*buffer, step_off_paren)):
                return result
    return result


@contextmanager
def jedi_settings(**settings):
    """Temporarily set jedi.settings."""
    old = {name: getattr(jedi.settings, name) for name in settings}
    vars(jedi.settings).update(settings)
    try:
        yield
    finally:
        vars(jedi.settings).update(old)


def add_image_handler(cls, func):
    """Add a handler to try first, replacing any previous definition of it."""
    def key(cls, func):
        return cls.__module__, cls.__qualname__, func.__module__, func.__qualname__

    result_image_handlers[:] = [(cls, func)] + [
        old for old in result_image_handlers if key(*old) != key(cls, func)]


class _MethodImage:
    """An image handler defined by decorating a method; registered for its class."""

    def __init__(self, func):
        self.func = func

    def __set_name__(self, owner, attr):
        add_image_handler(owner, self.func)
        setattr(owner, attr, self.func)


def swank_image(cls_or_method):
    """Decorator defining how to display objects as images.

    @swank_image(SomeType) on a function defines the image for instances of
    SomeType; @swank_image on a method defines it for instances of its class.
    The function takes the object and returns a SwankImage, or None to try the
    other handlers that apply. The most recently defined handler is tried first."""
    if not inspect.isclass(cls_or_method):
        return _MethodImage(cls_or_method)

    def decorator(func):
        add_image_handler(cls_or_method, func)
        return func

    return decorator


def get_result_image(result):
    """Returns SwankImage if result could be rendered as image, otherwise None."""
    if result is not None:
        for cls, handler in result_image_handlers:
            if isinstance(result, cls):
                if image := handler(result):
                    return image
