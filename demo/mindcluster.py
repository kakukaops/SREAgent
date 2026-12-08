"""Compatibility entry point for modules.cluster_diagnostics.src.mindcluster."""
import sys

if __name__ == "__main__":
    from pathlib import Path
    from runpy import run_module

    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    run_module("modules.cluster_diagnostics.src.mindcluster", run_name="__main__", alter_sys=True)
else:
    from importlib import import_module

    sys.modules[__name__] = import_module("modules.cluster_diagnostics.src.mindcluster")
