import inspect
import re
import sys

from .swank_common import defslimefun, request


def commonprefix(a, b):
    """Longest common leading substring of a and b."""
    n = next((i for i, (x, y) in enumerate(zip(a, b)) if x != y), min(len(a), len(b)))
    return a[:n]


@defslimefun
def get_candidates(name, all=False):
    """Return a list of modules containing name."""
    found = []
    for mod_name, mod in sorted(sys.modules.items()):
        if all:
            members = dict(inspect.getmembers(mod))
        else:
            members = mod.__dict__

        if name in members:
            obj = members[name]
            if not all:
                if hasattr(obj, '__qualname__'):
                    # to avoid showing other modules that reimported it
                    obj_module = getattr(obj, '__module__', None) or mod_name
                    if not re.match(rf'_?{mod_name}(\.|$)', obj_module):
                        continue
                # avoid private modules
                if '._' in mod_name or mod_name.startswith('_'):
                    continue
                # only show the most parent option within a package
                if any(mod_name.startswith(f + '.') for f in found):
                    continue
            found.append(mod_name)

            doc = inspect.getdoc(obj)
            if doc:
                doc = doc.splitlines()[0]

            prefix = commonprefix(request.module, mod_name)

            if sys.modules[mod_name].__package__ == mod_name == prefix:
                prefix += '.'
                mod_name = ''

            if '.' in prefix:
                dots = request.module.removeprefix(prefix).count('.') + 1
                mod_name = '.' * dots + mod_name.rsplit('.', maxsplit=1)[-1]

            yield mod_name, doc


@defslimefun
def get_relative(name):
    """Return relative import statement if found."""
    module = request.module
    dots = ''
    for _ in range(3):
        if '.' in module:
            module = module[:module.rfind('.')]
            dots += '.'
            if module + '.' + name in sys.modules:
                return f"from {dots} import {name}"
