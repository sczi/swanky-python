import inspect
import re
import sys
from os.path import commonprefix

from . import swank_common
from .swank_common import defslimefun


@defslimefun
def get_candidates(name, all=False):
    "Return a list of modules containing name."
    found = []
    for mod_name, mod in sorted(sys.modules.items()):
        if name in (n for n, _ in inspect.getmembers(mod)):
            obj = mod.__dict__[name]
            if not all:
                if inspect.isclass(obj) or inspect.isroutine(obj):
                    # to avoid showing other modules that reimported it
                    if not re.match(mod_name + r'(\.|$)', obj.__module__):
                        continue
                # avoid private modules
                if '._' in mod_name:
                    continue
                # only show the most parent option within a package
                if any(mod_name.startswith(f + '.') for f in found):
                    continue
            found.append(mod_name)

            doc = inspect.getdoc(obj)
            if doc:
                doc = doc.splitlines()[0]

            prefix = commonprefix([swank_common.module, mod_name])

            if sys.modules[mod_name].__package__ == mod_name == prefix:
                prefix += '.'
                mod_name = ''

            if '.' in prefix:
                dots = swank_common.module.removeprefix(prefix).count('.') + 1
                mod_name = '.' * dots + mod_name.rsplit('.', maxsplit=1)[-1]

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
