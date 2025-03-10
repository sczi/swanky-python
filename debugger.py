import sys


pydb_initial_frames = 20
pydb_is_stepping = False
pending_continuations = []


def debugger_info_for_emacs(start, end):
    return [debugger_condition_for_emacs(),
            format_restarts_for_emacs(),
            backtrace(start, end),
            pending_continuations]


def debugger_condition_for_emacs():
    type, value, _ = sys.exc_info()
    return [str(value), f"   [Exception of type {type.__name__}]", None]


def format_restarts_for_emacs():
    return [["abort", "Exit debugger, returning to top level."]]


def backtrace(start, end):
    return []
