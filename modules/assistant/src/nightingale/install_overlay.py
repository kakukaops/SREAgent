"""Install the SRE adapter into a supported Nightingale source checkout."""
import argparse
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("upstream", type=Path)
    root = parser.parse_args().upstream
    center = root / "center/center.go"
    marker = "\tcenterRouter.Config(r)"
    hook = "\tcenterRouter.AgentToolSourcesHook = centerrt.SREToolSources\n"
    source = center.read_text()
    if source.count(marker) != 1:
        parser.error("unexpected Nightingale router bootstrap")
    here = Path(__file__).resolve().parent
    test_source = here.parents[1] / "tests" / "nightingale" / "sre_tool_source_test.go"
    for source_file in (here / "sre_tool_source.go", test_source):
        adapter = root / "center/router" / source_file.name
        adapter.write_bytes(source_file.read_bytes())
    for name in ("training-interruption", "training-slow-step"):
        skill_source = here.parent / "skills" / name / "SKILL.md"
        skill = root / "aiagent/skill/embedded/builtin" / name / "SKILL.md"
        skill.parent.mkdir(parents=True, exist_ok=True)
        skill.write_bytes(skill_source.read_bytes())
    if hook + marker not in source:
        center.write_text(source.replace(marker, hook + marker))


if __name__ == "__main__":
    main()
