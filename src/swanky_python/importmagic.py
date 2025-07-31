import sys


from .swank_common import defslimefun


@defslimefun
def get_candidates(name):
    "Return a list of modules containing name."
    for mod_name, mod in sys.modules.items():
        if name in mod.__dict__ \
           and '._' not in mod_name \
           and mod.__dict__.get(name).__module__.startswith(mod_name):
            yield mod_name
