import asyncio
import importlib
import inspect
import io
import os
import sys
import textwrap
import threading
import time
from datetime import timedelta
from dis import Bytecode
from pprint import pprint

from psutil import Process
from sexpdata import Symbol

from . import debugger, inspector, server, swank_common, swank_help
from .inspector import inspect_object, reset_inspector
from .swank_common import (_keyword_list, cache_source, defslimefun,
                           emacs_location, filename_to_module_name, get_jedi,
                           get_result_image, import_module, jedilock,
                           python_eval, repr, request, resolve_name,
                           safe_signature, sldb_frame, sldb_local,
                           source_location, type_name)
from .swank_repl import module_string_for_prompt

async_task_list = []
list_threads_mode = None


@defslimefun
def connection_info():
    uname = os.uname()
    return {
        "pid": os.getpid(),
        "style": Symbol(":spawn"),
        "encoding": {"coding-systems": ["utf-8-unix", "iso-latin-1-unix"]},
        "lisp-implementation": {
            "type": "PYTHON",
            "name": "python",
            "version": sys.version,
            "program": sys.executable,
        },
        "machine": {
            "instance": uname.nodename,
            "type": uname.machine,
            "version": uname.version,
        },
        "modules": list(sys.modules.keys()),
        "package": {"name": swank_common.initial_module, "prompt": ">>>"},
        "version": "2.32.git",
    }


@defslimefun
def swank_require(contribs):
    return contribs


@defslimefun
def init_presentations():
    pass


@defslimefun
def _menu_choices_for_presentation_id(id):
    pass


@defslimefun
def lookup_presented_object(id):
    """Return object associated with presentation `id`."""
    try:
        if isinstance(id, int):
            return swank_common.presentations[id], True
        elif isinstance(id, list) and id[0] == Symbol(':frame-var'):
            _thread_id, frame, index = id[1:]
            return sldb_local(frame, index), True
    except IndexError:
        return None, False


@defslimefun
def _swank_pprint(values):
    with io.StringIO() as s:
        for value, _ in values:
            pprint(value, stream=s)
        return s.getvalue()


@defslimefun
def pprint_inspector_part(part):
    return _swank_pprint([[inspector_nth_part(part), True]])


@defslimefun
def operator_arglist(name, _module):
    """Returns the arglist if name is a function."""
    obj, _name = resolve_name(name)
    if callable(obj):
        if sig := safe_signature(obj):
            return name + str(sig)
    elif obj is None:
        return jedi_arglist(name)


def signatures_at_point():
    """Jedi signatures of the call around point, then of the names at point.
    Lazy, so consume it while holding jedi_lock."""
    j, position = get_jedi(step_off_paren=False)
    yield from j.get_signatures(*position)
    for name in j.infer(*position):
        yield from name.get_signatures()


@jedilock
def jedi_arglist(name):
    """Arglist from the source of the function `name` at point, for those with
    no live object to inspect, such as a nested def."""
    short_name = name.rpartition('.')[2]
    return next((s.to_string() for s in signatures_at_point() if s.name == short_name),
                None)


@defslimefun
def find_definition_for_thing(lookup_result):
    """Returns source location for object."""
    return source_location(lookup_result[0])


@defslimefun
def find_source_location_for_emacs(spec):
    """Source location of the inspector part in `spec`, or else of its class."""
    _inspector, part = spec
    obj = inspector_nth_part(part)
    return (source_location(obj) or source_location(type(obj))
            or [Symbol(':error'), f"No source found for {type_name(obj)}"])


@defslimefun
def inspect_presentation(id, reset):
    if reset:
        reset_inspector()

    return inspect_object(lookup_presented_object(id)[0])


@defslimefun
def inspect_nth_part(part):
    return inspect_object(inspector.inspector_state.parts[part])


@defslimefun
def inspector_nth_part(part):
    return inspector.inspector_state.parts[part]


@defslimefun
def inspector_pop():
    if prev := inspector.inspector_state.previous:
        inspector.inspector_state = prev
        return inspector.inspector_state.to_elisp()


@defslimefun
def inspector_next():
    if next := inspector.inspector_state.next:
        inspector.inspector_state = next
        return inspector.inspector_state.to_elisp()


@defslimefun
def inspector_range(start, end):
    return inspector.inspector_state.prepare_range(start, end)


@defslimefun
def inspector_reinspect():
    inspector.inspector_state.explanation = ""
    return inspector.inspector_state.to_elisp()


@defslimefun
def quit_inspector():
    reset_inspector()


@defslimefun
@jedilock
def autodoc(context, *, print_right_margin=None):
    if signature := next(signatures_at_point(), None):
        try:
            if signature.index is not None:
                params = signature._signature.get_param_names(resolve_stars=True)
                param = params[signature.index]
                description = param.to_string()
                param.to_string = lambda: f"===> {description} <==="
                signature._signature.get_param_names = lambda resolve_stars: params
            return [signature.to_string(), True]
        except Exception:
            pass
    return [Symbol(':not-available'), True]


@defslimefun
def _from_string(string):
    return string


@defslimefun
def interactive_eval(string, _lines=None, _width=None, globals=None, locals=None):
    return "=> " + repr(python_eval(string, globals, locals))


@defslimefun
def interactive_eval_region(string, lines, width):
    return interactive_eval(textwrap.dedent(string), lines, width)


@defslimefun
def eval_region(string, filename=None, line=1, frame=None, buffer_text=None):
    """Eval `string`, the region of `filename` starting at `line`, in debugger
    `frame` if given. Code locations refer to `filename`, whose source is
    `buffer_text` when it has unsaved changes. Without `filename`, `string` is
    repl source."""
    if filename and buffer_text:
        cache_source(filename, buffer_text)
    globals = locals = None
    if frame is not None:
        f = sldb_frame(frame)
        globals, locals = f.f_globals, f.f_locals
    return "=> " + repr(python_eval(textwrap.dedent(string), globals, locals,
                                    filename=filename,
                                    first_line=line if filename else 1,
                                    save_result=not request.is_ai_request))


@defslimefun
def eval_regions(regions, filename):
    """Eval each (string, line) region of `filename` in order, as later ones can
    depend on earlier ones. Stops at the first error, like loading a file."""
    for string, line in regions:
        result = eval_region(string, filename, line)
    return result


@defslimefun
def compile_file_for_emacs(filename, load=False):
    return [Symbol(':compilation-result'), None, True, 0, load, filename]


@defslimefun
def load_file(filename):
    request.module = filename_to_module_name(filename)
    if request.module in sys.modules:
        with open(filename) as f:
            python_eval(f.read(), filename=filename, record=False,
                        save_result=not request.is_ai_request)
    else:
        import_module(request.module)


@defslimefun
def quit_lisp():
    server.stop()


@defslimefun
def list_all_package_names(_nicknames):
    return sys.modules.keys()


@defslimefun
def set_package(name):
    if '/' in name:
        name = filename_to_module_name(name)
    return [name, module_string_for_prompt(name)]


@defslimefun
def clear_repl_results():
    swank_common.presentations = []
    return True


@defslimefun
def init_inspector(string, definition=None):
    if definition:
        obj, _name = resolve_name(definition)
        if obj is None:
            raise NameError(f"'{definition}' not found")
    else:
        obj = python_eval(string)
    return inspect_object(obj)


@defslimefun
def _guess_package(name):
    if name in sys.modules:
        return name
    else:
        return filename_to_module_name(name)


@defslimefun
def set_default_directory(directory):
    os.chdir(directory)
    return directory


def _format_duration(seconds):
    return str(timedelta(seconds=round(seconds)))


def thread_info():
    yield _keyword_list('id', 'name', 'status', 'in function', 'CPU time', 'run time')
    for thread in threading.enumerate():
        now = time.time()
        p = Process(thread.native_id)
        with p.oneshot():
            status = p.status()
            start_time = p.create_time()

        thread_cpu = {}
        for id, user_time, system_time in Process().threads():
            thread_cpu[id] = user_time + system_time

        try:
            frame = sys._current_frames()[thread.ident]
        except KeyError:
            function_name = "n/a"
        else:
            function_name = inspect.getframeinfo(frame).function

        yield [thread.native_id,
               thread.name,
               status,
               function_name,
               _format_duration(thread_cpu[thread.native_id]),
               _format_duration(now - start_time)]


def _task_status(task):
    if task.done():
        if task.cancelled():
            return "cancelled"
        elif task.exception():
            return "exception"
        else:
            return "done"
    else:
        if task.get_coro().cr_suspended:
            return "suspended"
        else:
            return "running"


def async_task_info():
    yield _keyword_list('name', 'status', 'coroutine')
    global async_task_list
    async_task_list = list(asyncio.all_tasks(swank_common.event_loop))
    for task in async_task_list:
        if task.done():
            coro_name = "n/a"
        else:
            coro_name = task.get_coro().cr_code.co_name

        yield [task.get_name(), _task_status(task), coro_name]


@defslimefun
def toggle_list_threads_tasks():
    global list_threads_mode
    if list_threads_mode == 'threads':
        list_threads_mode = 'tasks'
    else:
        list_threads_mode = 'threads'


@defslimefun
def list_threads():
    if list_threads_mode == 'threads':
        return thread_info()
    else:
        return async_task_info()


@defslimefun
def debug_nth_thread(n):
    if list_threads_mode == 'threads':
        debugger.debug_thread(threading.enumerate()[n])
    else:
        task = async_task_list[n]
        debugger.start_debugger(Exception("Interrupt from Emacs"),
                                request.thread,
                                reversed(task.get_stack()))


@defslimefun
def kill_nth_thread(n):
    if list_threads_mode == 'tasks':
        swank_common.event_loop.call_soon_threadsafe(async_task_list[n].cancel)
    else:
        raise Exception("python doesn't support killing threads")


@defslimefun
@jedilock
def find_definition():
    j, position = get_jedi()
    names = j.goto(*position, follow_imports=True)
    if names:
        name = names[0]
        return emacs_location(name.module_path, name.line, name.column)


@defslimefun
def asdf_system_directory(name):
    return str(importlib.metadata.distribution(name)._path)


@defslimefun
def operate_on_system_for_emacs(name, op_type):
    if op_type == Symbol('load-op'):
        for package in swank_help.distribution_packages[name]:
            import_module(package)
        return [Symbol(':compilation-result'), None, True, 0, None, None]
    else:
        raise Exception("unimplemented")


def disassemble(name, obj, current_offset=None):
    return f"Bytecode for {name}:\n\n{Bytecode(obj, current_offset=current_offset).dis()}"


@defslimefun
def disassemble_form(name):
    name = name.removeprefix("'")
    obj, _name = resolve_name(name)
    if obj is None:
        raise NameError(f"'{name}' not found")
    return disassemble(name, obj)


@defslimefun
def add_path(dir):
    if dir not in sys.path:
        sys.path.append(dir)


@defslimefun
@jedilock
def xref(type, name):
    if type != Symbol(':references'):
        raise NotImplementedError("swank:xref not yet supported for type: " + type)

    j, position = get_jedi()

    def name(reference):
        if reference.full_name:
            return reference.full_name.split('.')[-2]
        else:
            return reference.name

    return [[name(r), emacs_location(r.module_path, r.line, r.column)]
            for r in j.get_references(*position)]


def try_saving_image_for_org_babel(result):
    """If possible, return `result` as image data for org-babel.

    Returns __slime_py_org_image__:type:base64-data when `result` can be rendered
    as an image, otherwise returns `result` unchanged.
    """
    if image := get_result_image(result):
        return f"__slime_py_org_image__:{image.type}:{image.data}"
    return result


@defslimefun
def eval_and_grab_output(string):
    output, result = python_eval(string, capture_output=True)
    return [output, repr(result)]


@defslimefun
def buffer_first_change(filename):
    return None


for name in ['documentation_symbol', 'describe_symbol', 'describe_function', 'apropos_list_for_emacs']:
    exec(f"""
@defslimefun
def {name}(*args):
    raise swank_common.Abort("Use slime-help-symbol")
    """, globals())
