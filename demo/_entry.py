"""Bootstrap the repository path for scripts launched directly from demo/."""
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from modules.common.legacy_entry import forward
