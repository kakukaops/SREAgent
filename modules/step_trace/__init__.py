"""Gray-fault diagnosis. Legacy python -m modules.step_trace.<experiment> entry points."""
from pathlib import Path

_lab = Path(__file__).parent / "lab"
if _lab.is_dir():
    __path__.append(str(_lab))
