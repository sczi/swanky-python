import inspect
import re
import sys

from . import swank_common
from .swank_common import defslimefun


@defslimefun
def get_candidates(name):
    "Return a list of modules containing name."
    package = sys.modules[swank_common.module].__package__

    for mod_name, mod in sys.modules.items():
        if name in mod.__dict__ \
           and '._' not in mod_name \
           and re.match(mod_name + r'(\.|$)',
                        getattr(mod.__dict__[name], '__module__', '')):
            doc = inspect.getdoc(mod.__dict__[name])
            if doc:
                doc = doc.splitlines()[0]

            if package and mod_name.startswith(package):
                yield mod_name.removeprefix(package), doc
            else:
                yield mod_name, doc


@defslimefun
def is_relative(name):
    "Return true if name is a module relative to the current."
    last_dot = swank_common.module.rfind('.')
    if last_dot != -1:
        return swank_common.module[:last_dot + 1] + name in sys.modules
