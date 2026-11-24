"""Install the SRE adapter into a Nightingale v9.3.0 source checkout."""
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
    for filename in ("sre_tool_source.go", "sre_tool_source_test.go"):
        adapter = root / "center/router" / filename
        adapter.write_bytes(Path(__file__).with_name(filename).read_bytes())
    demo = Path(__file__).resolve().parents[1] / "demo"
    for name, skill_source in {
        "training-interruption": demo / "SKILL.md",
        "training-slow-step": demo / "skills/training-slow-step/SKILL.md",
    }.items():
        skill = root / "aiagent/skill/embedded/builtin" / name / "SKILL.md"
        skill.parent.mkdir(parents=True, exist_ok=True)
        skill.write_bytes(skill_source.read_bytes())
    if hook + marker not in source:
        center.write_text(source.replace(marker, hook + marker))


if __name__ == "__main__":
    main()
