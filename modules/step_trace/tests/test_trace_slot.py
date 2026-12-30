"""Exercise the actual slot implementation with a CPU-only fake device."""
import shutil
import subprocess
from pathlib import Path

import pytest


@pytest.mark.skipif(not shutil.which("gcc"), reason="C compiler unavailable")
def test_dispatch_slot(tmp_path):
    exe = tmp_path / "test_slot"
    source = Path(__file__).parents[1] / "probe" / "test_slot.c"
    subprocess.run(["gcc", "-std=c11", "-pthread", "-Wall", "-Wextra", "-Werror", str(source),
                    "-o", str(exe)], check=True)
    output = subprocess.check_output([str(exe)], text=True)
    assert "9 records / 128 steps" in output


@pytest.mark.skipif(not shutil.which("gcc"), reason="C compiler unavailable")
def test_group_sequence(tmp_path):
    exe = tmp_path / "test_sequence"
    source = Path(__file__).parents[1] / "probe" / "test_group_sequence.c"
    subprocess.run(["gcc", "-std=c11", "-Wall", "-Wextra", "-Werror", str(source),
                    "-o", str(exe)], check=True)
    assert "selected=101" in subprocess.check_output([str(exe)], text=True)
