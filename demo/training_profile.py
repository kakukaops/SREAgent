"""Look up operator-published summaries of existing training profiles."""
import json
import re
from pathlib import Path

IDENTITY = ("cluster_id", "namespace", "run_id", "attempt_id", "step_id")
IDENTIFIER = re.compile(r"[A-Za-z0-9_-][A-Za-z0-9_.:-]{0,127}")
MAX_BYTES = 200 * 1024


def profile_identity(args):
    identity = {key: args.get(key) for key in IDENTITY}
    for key in IDENTITY[:-1]:
        if not isinstance(identity[key], str) or not IDENTIFIER.fullmatch(identity[key]):
            raise ValueError(f"invalid {key}")
    step = identity["step_id"]
    if not isinstance(step, str) or not re.fullmatch(r"0|[1-9][0-9]{0,17}", step):
        raise ValueError("invalid step_id")
    return identity


def read_profile(root, namespace, args):
    identity = profile_identity(args)
    step = identity["step_id"]
    if namespace != identity["namespace"]:
        raise PermissionError("profile namespace is outside tool scope")

    result = {"identity": identity, "source": "profile_registry"}
    if not root:
        return dict(result, status="unconfigured")
    directory = Path(root).resolve()
    path = directory.joinpath(*(identity[key] for key in IDENTITY[:-1]), step + ".json")
    try:
        path = path.resolve()
        if not path.is_relative_to(directory):
            return dict(result, status="invalid_artifact")
        with path.open("rb") as handle:
            data = handle.read(MAX_BYTES + 1)
        if len(data) > MAX_BYTES:
            return dict(result, status="invalid_artifact")
        summary = json.loads(data)
        if (not isinstance(summary, dict) or summary.get("identity") != identity
                or not isinstance(summary.get("ranks"), list)
                or not summary["ranks"] or not isinstance(summary.get("clock_alignment"), dict)
                or not isinstance(summary.get("trace_ref"), str) or not summary["trace_ref"]):
            return dict(result, status="invalid_artifact")
    except FileNotFoundError:
        return dict(result, status="not_found")
    except (OSError, ValueError, RuntimeError):
        return dict(result, status="invalid_artifact")
    return dict(result, status="available", profile=summary)
