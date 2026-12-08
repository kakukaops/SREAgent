"""Compatibility entry point for demos.test_model."""
import sys

if __name__ == "__main__":
    from pathlib import Path
    from runpy import run_module

    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    run_module("demos.test_model", run_name="__main__", alter_sys=True)
else:
    from demos.test_model import MockModel
