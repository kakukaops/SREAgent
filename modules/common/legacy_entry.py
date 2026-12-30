"""Keep legacy imports and python -m commands bound to the same implementation."""
from importlib import import_module
import runpy
import sys


def forward(alias, target):
    if alias == "__main__":
        runpy.run_module(target, run_name="__main__", alter_sys=True)
    else:
        sys.modules[alias] = import_module(target)
