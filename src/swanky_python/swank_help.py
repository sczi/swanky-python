import importlib
import sys
from collections import defaultdict

from packaging.requirements import Requirement
from sexpdata import Symbol

from .swank_common import defslimefun, dict_to_alist

distribution_packages = defaultdict(set)
distributions = {}

for package, distributions in importlib.metadata.packages_distributions().items():
    for distribution in distributions:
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
