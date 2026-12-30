"""Offline proof of separation from a reviewed set of potential waits."""


def audit_wait(phase, contract, waits):
    """Inputs are pre-partitioned by run and attempt. Fail closed on missing evidence."""
    if not isinstance(phase, dict) or not isinstance(contract, dict):
        return "invalid_input"

    def named(value):
        return isinstance(value, str) and bool(value.strip())

    def time(value):
        return type(value) is int and 0 <= value < 2**64

    required = contract.get("dependencies")
    if (contract.get("coverage_verified") is not True or not named(contract.get("source_ref"))
            or not isinstance(required, list) or not 1 <= len(required) <= 16
            or not all(map(named, required)) or len(set(required)) != len(required)
            or not isinstance(waits, list) or len(waits) != len(required)):
        return "coverage_unknown"
    keys = ("run", "attempt", "node_uid", "phase", "clock", "step_id", "rank")
    if (not all(named(phase.get(k)) for k in keys[:5])
            or not time(phase.get("rank")) or not time(phase.get("step_id"))):
        return "invalid_identity"

    def matches(row):
        return isinstance(row, dict) and all(
            type(row.get(k)) is type(phase[k]) and row[k] == phase[k] for k in keys)

    if not matches(contract):
        return "contract_mismatch"
    begin, end, error = (phase.get(k) for k in ("begin_ns", "end_ns", "error_ns"))
    if (not all(map(time, (begin, end, error))) or end - begin <= 2 * error
            or type(phase.get("duration_ms")) not in (float, int)
            or phase["duration_ms"] != (end - begin) / 1_000_000):
        return "invalid_phase"
    missing = set(required)
    for wait in waits:
        if not matches(wait):
            return "identity_or_clock_mismatch"
        dep = wait.get("dependency")
        if not named(dep) or dep not in missing:
            return "unexpected_dependency"
        missing.remove(dep)
        need, release, err = (wait.get(k) for k in ("need_ns", "release_ns", "error_ns"))
        if not all(map(time, (need, release, err))) or release < need:
            return "invalid_wait"
        if not (end + error <= need - err or release + err <= begin - error):
            return "possible_overlap"
    return "separated"
