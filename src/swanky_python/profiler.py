"""A sampling profiler, built on `profiling.sampling` (Tachyon), sampling
swanky's own process from a background thread.

That thread holds the GIL while it samples, so a busy thread is usually seen
waiting for the GIL rather than running, and Tachyon's cpu and gil modes miss
it. Instead we sample all threads, and in cpu mode keep those that are running
or waiting to.

The async modes sample asyncio tasks rather than threads, so they miss code
not running in a task, and are always wall clock: async-running samples the
task each event loop is running, async-all every task, running or awaiting,
which counts a sample per task each tick.

A thread that gives up the GIL and promptly retakes it, as an event loop does
in select() between tasks, never waits the 5ms switch interval that would
force it to hand the GIL to our thread, which can then starve for as long as
the loop runs. So we lower the switch interval while sampling, from the
calling thread, as the sampler thread may never get the GIL to do it. And as
async-running would only see a task running if the loop gives up the GIL
mid-task, it lowers it further. That makes threads contending for the GIL
switch more often meanwhile."""

import os
import re
import sys
import sysconfig
import threading
import time
from collections import Counter, defaultdict

from profiling.sampling import sample as sampling
from profiling.sampling.constants import (PROFILING_MODE_ALL,
                                          THREAD_STATUS_GIL_REQUESTED,
                                          THREAD_STATUS_HAS_GIL,
                                          THREAD_STATUS_ON_CPU)
from profiling.sampling.heatmap_collector import normalize_location
from profiling.sampling.stack_collector import StackTraceCollector

from .swank_common import (Abort, code_objects, compile_source, defslimefun,
                           emacs_location, filename_to_module_name,
                           source_lines)

MODES = ('wall', 'cpu', 'async-running', 'async-all')
ASYNC = {'async-running': 'running', 'async-all': 'all'}  # Tachyon's async_aware
SWITCH_INTERVAL = {'async-running': 1e-6}  # seconds, while sampling
DEFAULT_SWITCH_INTERVAL = 1e-4
ACTIVE = THREAD_STATUS_HAS_GIL | THREAD_STATUS_ON_CPU | THREAD_STATUS_GIL_REQUESTED
THREAD_NAME = "Swank-profiler"
PKG = os.path.dirname(os.path.abspath(__file__)) + os.sep
LIBS = tuple({os.path.join(path, '') for key, path in sysconfig.get_paths().items()
              if key in ('stdlib', 'platstdlib', 'purelib', 'platlib')})


def _print(*args, **kwargs):
    """`sampling` prints its stats from our thread to whatever sys.stdout is at
    the time, maybe a REPL's: drop them, as the report has its own."""
    if threading.current_thread().name != THREAD_NAME:
        print(*args, **kwargs)


sampling.print = _print

# Stacks


def in_swank(frame):
    return frame.filename.startswith(PKG)


def in_library(frame):
    return frame.filename.startswith(LIBS)


def in_users_code(frame):
    """Whether `frame` is in the user's code: the REPL's, or a file that
    isn't swank's or a library's (nor <stdin> and the like)."""
    return (frame.filename.startswith('<repl source #')
            or not (frame.filename.startswith('<') or in_swank(frame) or in_library(frame)))


def is_real(frame):
    """Whether `frame` is Python code, not a native or GC frame."""
    return bool(frame.filename) and not frame.filename.startswith('[')


def frame_key(frame):
    """(filename, funcname), with tasks' default names, Task-<n>, all as Task,
    so that like tasks merge."""
    if frame.filename == '<task>':
        return frame.filename, re.sub(r'^Task-\d+', 'Task', frame.funcname)
    return frame.filename, frame.funcname


def keep(stack, include_swank=False):
    """The user's part of a root-first `stack`: without the swank frames that
    called it, or [] if it doesn't run the user's code, like swank idling or
    doing its own work."""
    if include_swank:
        return stack
    i = next((i for i, frame in enumerate(stack) if in_users_code(frame)), None)
    if i is None:
        return []
    return stack[i:] if any(map(in_swank, stack[:i])) else stack


def line_and_span(frame):
    """The (file, line) and (file, line, end line, col, end col) of `frame`,
    either of which is None when unknown."""
    lineno, end_lineno, col, end_col = normalize_location(frame.location)
    if lineno <= 0:
        return None, None
    span = (frame.filename, lineno, end_lineno, col, end_col) if col >= 0 else None
    return (frame.filename, lineno), span


class Collector(StackTraceCollector):
    """Counts samples of each stack, and of each line and expression in them,
    by itself (`self_`) and including what it called (`cum_`)."""
    running = True
    sampler_id = None  # the native id of the thread sampling

    def __init__(self, interval_usec, mode='cpu', include_swank=False):
        super().__init__(interval_usec)
        self.active_only = mode == 'cpu'
        self.async_aware = ASYNC.get(mode)
        self.include_swank = include_swank
        self.stacks = Counter()
        self.self_lines, self.cum_lines = Counter(), Counter()
        self.self_spans, self.cum_spans = Counter(), Counter()
        self.first_line = {}  # function key -> its smallest sampled line
        self.error = None

    def collect(self, stack_frames, timestamps_us=None):
        # Async samples are tasks, without thread statuses to filter on.
        self.skipped = set() if self.async_aware else {
            thread.thread_id for interpreter in stack_frames
            for thread in interpreter.threads
            if thread.thread_id == self.sampler_id
            or self.active_only and not thread.status & ACTIVE}
        super().collect(stack_frames, timestamps_us)

    def process_frames(self, frames, thread_id, weight=1):
        if thread_id in self.skipped:
            return
        stack = keep([f for f in reversed(frames) if is_real(f)], self.include_swank)
        if not stack:
            return
        self.stacks[tuple(map(frame_key, stack))] += weight
        seen = set()
        for i, frame in enumerate(reversed(stack)):  # leaf first
            line, span = line_and_span(frame)
            if line is None:
                continue
            key = frame_key(frame)
            self.first_line[key] = min(self.first_line.get(key, line[1]), line[1])
            for loc, self_counts, cum_counts in [(line, self.self_lines, self.cum_lines),
                                                 (span, self.self_spans, self.cum_spans)]:
                if loc is None:
                    continue
                if i == 0:
                    self_counts[loc] += weight
                if loc not in seen:  # count recursion once
                    seen.add(loc)
                    cum_counts[loc] += weight

    def export(self, filename):
        pass

# Report


def char_column(text, col):
    """The character offset in `text` of UTF-8 byte offset `col`."""
    return len(text.encode()[:col].decode(errors='ignore'))


def def_lines(file):
    """{qualname: line it's defined on} for the functions in `file`."""
    try:
        module = compile_source(''.join(source_lines(file)))
    except (OSError, SyntaxError, ValueError):
        return {}
    return {code.co_qualname: code.co_firstlineno for code in code_objects(module)}


def module_name(file):
    try:
        return filename_to_module_name(file, ask=False)
    except (Abort, OSError, ValueError):
        return None


def location(file, line):
    try:
        return emacs_location(file, line)
    except (OSError, IndexError):
        return None


def function_info(keys, first_line):
    """A plist for each function (file, qualname) in `keys`."""
    files = {file for file, _ in keys}
    modules = {file: module_name(file) for file in files}
    lines_of = {file: def_lines(file) for file in files}
    names = [f"{modules[file]}.{qualname}" if modules[file]
             else f"{qualname} ({os.path.basename(file)})"
             for file, qualname in keys]
    duplicated = {name for name, n in Counter(names).items() if n > 1}
    functions = []
    for (file, qualname), name in zip(keys, names):
        line = lines_of[file].get(qualname) or first_line.get((file, qualname), 1)
        functions.append({'name': f"{name} ({file})" if name in duplicated else name,
                          'qualname': qualname, 'file': file, 'line': line,
                          'location': location(file, line),
                          # a name slime-help can look up
                          'help': name if modules[file] and '<' not in qualname else None})
    return functions


def file_info(collector):
    """A plist of the sampled lines and expressions of each real file."""
    by_file = defaultdict(lambda: ([], []))
    for (file, line), cum in collector.cum_lines.items():
        by_file[file][0].append((line, cum))
    for span, cum in collector.cum_spans.items():
        by_file[span[0]][1].append((span, cum))
    files = []
    for file, (lines, spans) in sorted(by_file.items()):
        try:
            if file.startswith('<'):
                continue
            text = [line.rstrip('\r\n') for line in source_lines(file)]
        except OSError:
            continue
        files.append(
            {'file': file,
             'lines': [[line, collector.self_lines[file, line], cum, text[line - 1]]
                       for line, cum in sorted(lines) if line <= len(text)],
             'spans': [[line, char_column(text[line - 1], col),
                        end_line, char_column(text[end_line - 1], end_col),
                        collector.self_spans[span], cum]
                       for span, cum in sorted(spans)
                       for _, line, end_line, col, end_col in [span]
                       if line <= end_line <= len(text)]})
    return files


def report(collector, mode, duration):
    """The profile, as Emacs wants it."""
    keys = sorted({key for stack in collector.stacks for key in stack})
    ids = {key: i for i, key in enumerate(keys)}
    return {'mode': mode,
            'samples': collector.stacks.total(),
            'duration': duration,
            'interval-usec': collector.sample_interval_usec,
            'functions': function_info(keys, collector.first_line),
            'stacks': [[count, *(ids[key] for key in stack)]
                       for stack, count in collector.stacks.items()],
            'files': file_info(collector)}

# Slime functions


running = None  # (collector, thread, mode, start time) while profiling


@defslimefun
def start_profiling(mode='cpu', interval_usec=1000, include_swank=False):
    global running
    if running:
        raise Abort("Already profiling")
    mode = str(mode).lstrip(':')
    if mode not in MODES:
        raise Abort(f"Unknown profiling mode {mode}, not one of {', '.join(MODES)}")
    collector = Collector(interval_usec, mode, include_swank)
    try:
        profiler = sampling.SampleProfiler(os.getpid(), interval_usec, all_threads=True,
                                           mode=PROFILING_MODE_ALL,
                                           skip_non_matching_threads=False)
    except (RuntimeError, SystemExit) as e:
        raise Abort(f"Can't profile: {e}")

    switch_interval = sys.getswitchinterval()
    sys.setswitchinterval(min(switch_interval,
                              SWITCH_INTERVAL.get(mode, DEFAULT_SWITCH_INTERVAL)))

    def sample():
        collector.sampler_id = threading.get_native_id()
        try:
            profiler.sample(collector, async_aware=collector.async_aware)
        except BaseException as e:
            collector.error = e
        finally:
            sys.setswitchinterval(switch_interval)

    thread = threading.Thread(target=sample, name=THREAD_NAME, daemon=True)
    running = collector, thread, mode, time.perf_counter()
    thread.start()
    return f"Profiling ({mode}, {interval_usec}µs)…"


@defslimefun
def stop_profiling():
    global running
    if not running:
        raise Abort("Not profiling")
    collector, thread, mode, start = running
    running = None
    collector.running = False
    thread.join()
    if collector.error:
        raise Abort(f"Profiling failed: {collector.error!r}")
    return report(collector, mode, time.perf_counter() - start)


@defslimefun
def profiling_p():
    return running is not None
