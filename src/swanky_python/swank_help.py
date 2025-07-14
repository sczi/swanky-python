import importlib.metadata
import inspect
import sys
from collections import defaultdict

from packaging.requirements import Requirement
from sexpdata import Symbol

from .swank_common import defslimefun, dict_to_alist
from .inspector import isdunder

distribution_packages = defaultdict(set)
distributions = {}

for package, dists in importlib.metadata.packages_distributions().items():
    for distribution in dists:
        distribution_packages[distribution].add(package)

for distribution in importlib.metadata.distributions():
    distributions[distribution.name] = distribution


@defslimefun
def read_emacs_systems_info():
    for name in sorted(distributions, key=str.casefold):
        yield read_emacs_system_info(name)


@defslimefun
def read_emacs_system_info(name):
    name = Requirement(name).name
    packages = distribution_packages[name]
    distribution = distributions[name]
    info = {'type': Symbol(':system'),
            'name': name,
            'packages': packages,
            'loaded-p': all(package in sys.modules for package in packages)}
    if summary := distribution.metadata.json['summary']:
        info['documentation'] = summary
    if requires := distribution.requires:
        info['dependencies'] = requires
    return dict_to_alist(info)


def _symbol_type(obj):
    if inspect.isroutine(obj):
        return Symbol(':function')
    elif inspect.isclass(obj):
        return Symbol(':class')
    elif inspect.ismodule(obj):
        return Symbol(':package')
    else:
        return Symbol(':variable')


@defslimefun
def read_emacs_package_info(package):
    module = sys.modules[package]

    return dict_to_alist({'type': Symbol(':package'),
                          'name': package,
                          'documentation': inspect.getdoc(module),
                          'external-symbols': [dict_to_alist({'symbol': package + '.' + name,
                                                              'name': name,
                                                              'documentation': inspect.getdoc(obj)
                                                              if _symbol_type(obj) != Symbol(':variable') else None,
                                                              'package': package,
                                                              'type': _symbol_type(obj)})
                                               for name, obj in
                                               inspect.getmembers(module)
                                               if not isdunder(name)]})
