import _thread
import asyncio
import importlib
import inspect
import io
import logging
import os
import sys
import threading
import time
import traceback
from datetime import timedelta
from pprint import pprint

import jedi
import wat
from more_itertools.recipes import nth
from psutil import Process
from sexpdata import Symbol

from . import debugger, inspector, server, swank_common, swank_help
from .debugger import frame_locals, start_debugger
from .inspector import inspect_object, reset_inspector
from .swank_common import (Abort, _keyword_list, defslimefun, emacs_location,
                           filename_to_module_name, jedi_location, pydict,
                           python_eval, repr, resolve_name, swank_send)
from .swank_repl import module_string_for_prompt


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
        "version": "2.31.git",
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


def describe_to_string(object):
    return wat.str.gray(object)


@defslimefun
def _describe_to_string(presentation_lookup):
    """Return string describing object."""
    return describe_to_string(presentation_lookup[0])


@defslimefun
def describe_inspectee():
    return describe_to_string(inspector.inspector_state.object)


@defslimefun
def lookup_presented_object(id):
    """Return object associated with presentation ID."""
    try:
        if isinstance(id, int):
            return swank_common.presentations[id], True
        elif isinstance(id, list) and id[0] == Symbol(':frame-var'):
            _thread_id, frame, index = id[1:]
            return nth(debugger.backtraces[swank_common.thread].frames[frame].f_locals.values(), index), True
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
def fuzzy_completions(prefix, module):
    """Use jedi to get completions."""
    try:
        completions = [(completion.name, None, None, completion.type)
                       for completion in jedi.Script(code=prefix).complete(1, len(prefix), fuzzy=True)]
    except Exception:
        logging.exception("jedi failed to complete: %s", prefix)
        completions = []

    return [completions,
            # interrupted-p always nil
            None]


@defslimefun
def operator_arglist(name, module):
    """Returns the arglist if name is a function."""
    name += "("
    if signatures := jedi.Script(code=name).get_signatures(1, len(name)):
        return signatures[0].to_string()


@defslimefun
def find_definition_for_thing(lookup_result):
    """Returns source location for object."""
    object, _ = lookup_result
    try:
        file = inspect.getsourcefile(object)
    except TypeError:
        return None

    if file.startswith('<repl'):
        line = object.__code__.co_firstlineno
    else:
        line = inspect.getsourcelines(object)[1]

    return emacs_location(file, line)


@defslimefun
def inspect_presentation(id, reset):
    if reset:
        reset_inspector()

    return inspect_object(lookup_presented_object(id)[0])


@defslimefun
def inspector_toggle_verbose():
    inspector.inspector_state.is_verbose = not inspector.inspector_state.is_verbose
    return inspector.inspector_state.to_elisp()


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
def inspector_range(start, end):
    return inspector.inspector_state.prepare_range(start, end)


@defslimefun
def inspector_reinspect():
    return inspector.inspector_state.to_elisp()


@defslimefun
def autodoc(context, *, print_right_margin=None):
    statement, position = context
    if statement:
        # jedi doesn't return signature when on the opening and closing parenthesis
        if statement[position] in '()':
            if statement[position] == '(':
                position += 1
            statement = statement[:position] + ' ' + statement[position:]

        namespaces = [namespace for namespace in pydict() if namespace]
        i = jedi.Interpreter(statement, namespaces)
        signatures = i.get_signatures(*jedi_location(statement, position))
        if signatures:
            signature = signatures[0]
            if signature.index is not None:
                params = signature._signature.get_param_names(resolve_stars=True)
                param = params[signature.index]
                description = param.to_string()
                param.to_string = lambda: f"===> {description} <==="
                signature._signature.get_param_names = lambda resolve_stars: params
            return [signature.to_string(), True]
    return [Symbol(':not-available'), True]


@defslimefun
def _from_string(string):
    return string


@defslimefun
def sldb_abort():
    swank_send([Symbol(':return'), {'abort': None}, swank_common.id])
    swank_send([Symbol(':debug-return'), swank_common.thread, 1, False])
    swank_common.id = debugger.backtraces[swank_common.thread].id
    msg = repr(debugger.backtraces[swank_common.thread].exception)
    del debugger.backtraces[swank_common.thread]
    raise Abort(msg)


@defslimefun
def throw_to_toplevel():
    sldb_abort()


@defslimefun
def interactive_eval(string, globals=None, locals=None):
    return "=> " + repr(python_eval(string, globals, locals))


@defslimefun
def interactive_eval_region(string):
    return interactive_eval(string)


@defslimefun
def eval_string_in_frame(string, frame_id, package):
    frame = debugger.backtraces[swank_common.thread].frames[frame_id]
    return interactive_eval(string, frame.f_globals, frame.f_locals)


@defslimefun
def frame_package_name(frame_id):
    return debugger.backtraces[swank_common.thread].frames[frame_id].f_globals['__name__']


@defslimefun
def frame_locals_and_catch_tags(frame_id):
    return [frame_locals(frame_id), None]


@defslimefun
def frame_source_location(frame_id):
    info = inspect.getframeinfo(debugger.backtraces[swank_common.thread].frames[frame_id])

    return emacs_location(info.filename, info.positions.lineno, info.positions.col_offset,
                          info.positions.end_lineno, info.positions.end_col_offset)


@defslimefun
def compile_file_for_emacs(filename, load=False):
    return [Symbol(':compilation-result'), None, True, 0, load, filename]


@defslimefun
def load_file(filename):
    with open(filename) as f:
        python_eval(f.read(), filename=filename)


@defslimefun
def backtrace(start, end):
    return debugger.backtrace(start, end)


@defslimefun
def debugger_info_for_emacs(start, end):
    return debugger.debugger_info_for_emacs(start, end)


@defslimefun
def quit_lisp():
    server.stop()
    _thread.exit()


@defslimefun
def list_all_package_names(_nicknames):
    return sys.modules.keys()


@defslimefun
def set_package(name):
    if '/' in name:
        name = filename_to_module_name(name)
    return [name, module_string_for_prompt(name)]


@defslimefun
def invoke_nth_restart_for_emacs(_level, _n):
    sldb_abort()


@defslimefun
def clear_repl_results():
    swank_common.presentations = []
    return True


@defslimefun
def init_inspector(string, _definition=None):
    return inspect_object(python_eval(string))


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
    yield _keyword_list('id', 'name', 'status', 'in function', 'CPU', 'run time')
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


async_task_list = []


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


list_threads_mode = 'threads'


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
        thread = threading.enumerate()[n]
        try:
            frame = sys._current_frames()[thread.ident]
        except KeyError:
            raise Exception("Frame not found for thread.")
        swank_common.id = None
        start_debugger(Exception("Interrupt from Emacs"), thread.native_id,
                       [frame for frame, _lineno in traceback.walk_stack(frame)])
    else:
        task = async_task_list[n]
        swank_common.id = None
        start_debugger(Exception("Interrupt from Emacs"), swank_common.thread, reversed(task.get_stack()))


@defslimefun
def kill_nth_thread(n):
    if list_threads_mode == 'tasks':
        swank_common.event_loop.call_soon_threadsafe(async_task_list[n].cancel)
    else:
        raise Exception("python doesn't support killing threads")


@defslimefun
def find_definitions_for_emacs(name):
    object, _module = resolve_name(name)
    if object:
        if location := find_definition_for_thing((object, True)):
            return [["", location]]

    return None


@defslimefun
def asdf_system_directory(name):
    return str(importlib.metadata.distribution(name)._path)


@defslimefun
def operate_on_system_for_emacs(name, op_type):
    if op_type == Symbol('load-op'):
        for package in swank_help.distribution_packages[name]:
            importlib.import_module(package)
        return [Symbol(':compilation-result'), None, True, 0, None, None]
    else:
        raise Exception("unimplemented")
