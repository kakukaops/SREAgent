"""Prepare the upstream Nightingale configuration for the isolated demo."""
import argparse
import re
import shutil
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("upstream", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    config = args.output / "config.toml"
    if config.exists():
        parser.error(f"configuration already exists at {config}")
    shutil.copytree(args.upstream / "etc", args.output, dirs_exist_ok=True)
    source = config.read_text()
    for key, value in {
        "Host": '"127.0.0.1"', "Port": "17086", "DSN": '"/sre-demo/n9e.db"',
        "Address": '"127.0.0.1:16379"', "RedisType": '"standalone"',
    }.items():
        source, count = re.subn(rf"(?m)^{key} = [^\n]+", f"{key} = {value}", source, count=1)
        if count != 1:
            parser.error(f"missing config field {key}")
    if "[Center.AIAgent]" not in source:
        source += '\n[Center.AIAgent]\nSkillsPath = "/sre-demo/skills"\n'
    config.write_text(source)


if __name__ == "__main__":
    main()
