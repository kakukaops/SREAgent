"""Stream an existing single-attempt, single-rank MindFormers LossCallback log."""
import argparse
import json
import re

MESSAGE = re.compile(
    r"\{ step:\[ *(\d{1,19})/ *(\d{1,19})\], consumed_samples: (\d{1,19}), "
    r"global_batch_size: (\d{1,19}), loss: [^,]*, per_step_time: *(\d{1,19})ms, "
    r"skipped_steps: (\d{1,19}), consecutive_skipped_steps: (\d{1,19})(?:, [^{}]*)? \}"
)


def audit(lines):
    previous = None
    for number, line in enumerate(lines, 1):
        if "per_step_time" not in line and "{ step:[" not in line:
            continue
        match = MESSAGE.search(line)
        if not match or line.count("{ step:[") != 1 or line.count("per_step_time") != 1:
            previous = None
            yield dict(line=number, issues=["unsupported_format"])
            continue
        step, limit, samples, batch, ms, skipped, streak = map(int, match.groups())
        issues = []
        if not (0 < step <= limit and samples >= batch > 0 and ms > 0 and streak <= skipped):
            issues.append("invalid_values")
        if streak:
            issues.append("skipped")
        if previous is None:
            issues.append("no_previous")
        else:
            old_step, old_limit, old_samples, old_batch, old_skipped = previous
            if step != old_step + 1 or limit != old_limit:
                issues.append("discontinuous")
            if samples - old_samples != batch:
                issues.append("sample_delta")
            if batch != old_batch:
                issues.append("batch_changed")
            if skipped != old_skipped:
                issues.append("skip_counter_changed")
        previous = None if "invalid_values" in issues else (step, limit, samples, batch, skipped)
        yield dict(line=number, step_id=step, callback_ms=ms, consumed_samples=samples,
                   global_batch_size=batch, skipped_steps=skipped, consecutive_skipped_steps=streak,
                   issues=issues)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("log")
    args = parser.parse_args()
    with open(args.log, encoding="utf-8", errors="replace") as stream:
        for result in audit(stream):
            print(json.dumps(result))
