"""Identifiers shared by training evidence registries."""
import re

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
