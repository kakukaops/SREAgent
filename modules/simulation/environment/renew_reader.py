"""Renew the running A3 Demo's read-only Kubernetes credential."""
import json
import os
import subprocess
import tempfile
from pathlib import Path

NODE = "sreagent-demo-control-plane"
TOOLS = "sreagent-demo-tools-1"


def docker(*args, **kwargs):
    return subprocess.run(["docker", *args], check=True, text=True, **kwargs)


def main():
    config = json.loads(docker(
        "exec", TOOLS, "kubectl", "config", "view", "--raw", "--minify", "--flatten", "-o", "json",
        capture_output=True,
    ).stdout)
    credential = docker(
        "exec", NODE, "kubectl", "-n", "sre-demo", "create", "token", "sre-reader",
        "--duration=" + os.getenv("SRE_READER_DURATION", "24h"), capture_output=True,
    ).stdout.strip()
    if len(config["users"]) != 1 or not credential:
        raise RuntimeError("Expected one Demo reader and a nonempty token")
    config["users"][0]["user"] = {"token": credential}

    with tempfile.TemporaryDirectory(prefix="sreagent-reader-") as folder:
        pending = Path(folder) / "kubeconfig"
        with open(pending, "x", opener=lambda path, flags: os.open(path, flags, 0o600)) as handle:
            json.dump(config, handle)
        docker("cp", str(pending), f"{TOOLS}:/state/kubeconfig.next")
        docker("exec", TOOLS, "sh", "-ec", """
            trap 'rm -f /state/kubeconfig.next' EXIT
            kubectl --kubeconfig /state/kubeconfig.next --request-timeout=5s -n sre-demo auth can-i list pods
            mv /state/kubeconfig.next /state/kubeconfig
        """)


if __name__ == "__main__":
    main()
