# AGENTS.md - Swanky Python

A python swank backend for use with emacs' slime. Also contains some elisp for
the slime frontend to work with python.

# Style

Write like Peter Norvig in pytudes: simple, concise, idiomatic, and readable.

# Tool use

When working on the python code, use `swanky_python_execute_python` to
introspect and interact with the python swank backend as you develop it. For
example, you can inspect variables and the program state, lookup help(...)
documentation for functions, run functions you've edited to test if they're
working as expected, etc.

When working on the elisp code, use `emacs_eval_elisp` to interact with the user's
emacs process to perform introspection, find information about functions, values
of variables etc. Use it to run and verify that code you write is working
correctly.

# Verification Commands

DO NOT compile files to check for warnings. After you are finished you will be
presented all warnings and errors from emacs' flycheck, including compiler
warnings.
DO NOT run all tests, they will also be automatically run after you are finished
and you will be notified if any failed.

DO use `emacs_eval_elisp` when editing elisp, and `swanky_python_execute_python`
when editing python, to perform runtime verification that the code you edited
works as expected.

# Tests

pytest is used, tests are in `tests/`
