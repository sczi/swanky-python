import inspect
import re
import sys
from os.path import commonprefix

from . import swank_common
from .swank_common import defslimefun


@defslimefun
def get_candidates(name, all=False):
    "Return a list of modules containing name."
    for mod_name, mod in list(sys.modules.items()):
        if name in (n for n, _ in inspect.getmembers(mod)):
            # if not all, we check:
            # '._' is not present to avoid private modules
            # that its __module__ starts with mod_name,
            # to avoid showing other modules that reimported it
            if all \
               or re.match(mod_name + r'(\.|$)',
                           getattr(mod.__dict__[name], '__module__', '')) \
               and '._' not in mod_name:
                doc = inspect.getdoc(mod.__dict__[name])
                if doc:
                    doc = doc.splitlines()[0]

                prefix = commonprefix([swank_common.module, mod_name])
                if sys.modules[mod_name].__package__ == mod_name == prefix:
                    prefix += '.'
                    mod_name = ''
                if '.' in prefix:
                    dots = swank_common.module.removeprefix(prefix).count('.') + 1
                    yield '.' * dots + mod_name.rsplit('.', maxsplit=1)[-1], doc
                else:
                    yield mod_name, doc


@defslimefun
def get_relative(name):
    "Return relative import statement if found."
    module = swank_common.module
    dots = ''
    for _ in range(3):
        if '.' in module:
            module = module[:module.rfind('.')]
            dots += '.'
            if module + '.' + name in sys.modules:
                return f"from {dots} import {name}"
