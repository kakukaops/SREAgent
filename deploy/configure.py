"""Configure the bundled Nightingale for its private Compose services."""
import re
import sys
import tomllib
from pathlib import Path


def configure(source):
    settings = {
        "HTTP": {"Host": '"0.0.0.0"', "Port": "17086"},
        # Neither heartbeat discovery nor Ibex's RPC scheduler can assume an
        # outbound network route in a single-host offline installation.
        "Alert.Heartbeat": {"IP": '"127.0.0.1"'},
        "Ibex": {"Enable": "false"},
        "DB": {"DBType": '"sqlite"', "DSN": '"/var/lib/sreagent/n9e.db"'},
        "Redis": {"Address": '"redis:6379"', "RedisType": '"standalone"'},
    }
    for section, fields in settings.items():
        pattern = rf"(?m)^\[{re.escape(section)}\][^\n]*\n.*?(?=^\[|\Z)"
        match = re.search(pattern, source, re.MULTILINE | re.DOTALL)
        if not match:
            raise ValueError(f"missing section {section}")
        body = match.group()
        for key, value in fields.items():
            body, count = re.subn(rf"(?m)^{key}[ \t]*=[^\n]*", f"{key} = {value}", body)
            if count != 1:
                raise ValueError(f"expected exactly one {section}.{key}")
        source = source[:match.start()] + body + source[match.end():]
    tomllib.loads(source)
    return source


if __name__ == "__main__":
    path = Path(sys.argv[1])
    path.write_text(configure(path.read_text()))
