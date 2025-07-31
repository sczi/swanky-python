import inspect
import sys
from os.path import commonprefix

from . import swank_common
from .swank_common import defslimefun


@defslimefun
def get_candidates(name):
    "Return a list of modules containing name."
    for mod_name, mod in sys.modules.items():
        if name in mod.__dict__ \
           and '._' not in mod_name:
            doc = inspect.getdoc(mod.__dict__[name])
            if doc:
                doc = doc.splitlines()[0]

                prefix = commonprefix([swank_common.module, mod_name])
                if prefix:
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
