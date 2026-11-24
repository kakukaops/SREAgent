"""Configure the two data sources of the loopback-only Nightingale demo."""
import getpass
import json
import os
from urllib.request import Request, urlopen

BASE_URL = "http://127.0.0.1:17086/api/n9e"


def request(path, payload, token=None):
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = Request(BASE_URL + path, json.dumps(payload).encode(), headers)
    with urlopen(req, timeout=20) as response:
        result = json.load(response)
    error = result.get("err") or result.get("error")
    if error:
        raise RuntimeError(error)
    return result.get("dat", result.get("data", result))


def main():
    username = os.getenv("SRE_DEMO_N9E_USER", "root")
    password = os.getenv("SRE_DEMO_N9E_PASSWORD") or getpass.getpass("夜莺密码：")
    token = request("/auth/login", {"username": username, "password": password})["access_token"]
    existing = {item["name"] for item in request("/datasource/list", {}, token)}
    for kind, category, port in [
        ("prometheus", "timeseries", 19090),
        ("elasticsearch", "logging", 19200),
    ]:
        name = f"sre-demo-{kind}"
        if name in existing:
            print(f"{name} already configured")
            continue
        address = f"http://127.0.0.1:{port}"
        settings = {"prometheus.cluster_name": "default"} if kind == "prometheus" else {
            "es.nodes": [address], "es.timeout": 5000, "es.version": "8.15.5",
            "es.cluster_name": "sre-demo",
        }
        try:
            request("/datasource/upsert", {
                "name": name, "identifier": name, "plugin_type": kind,
                "category": category, "http": {"url": address, "timeout": 5000},
                "settings": settings,
            }, token)
        except RuntimeError as error:
            if str(error) != "name already exists":
                raise
            print(f"{name} already configured")
        else:
            print(f"{name} configured")


if __name__ == "__main__":
    main()
