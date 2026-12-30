"""Read-only timing counterexamples for the Xing single-node walkthrough."""
import json

from modules.step_trace.lab.xing.xing_dependency import example, trace
from .blocking import replay
from .inject import DEFAULT


def review():
    # Identical ready and end stamps, different device starts. The finish
    # belongs to the local consumer's producer, not the entire group.
    for starts in ((80, 100), (80, 104)):
        ready, end = (80, 100), 105
        print("ready-to-end", end-max(ready), "start-to-end", end-max(starts),
              "gap between maxima", max(starts)-max(ready))

    cfg = json.loads(DEFAULT.read_text())
    batch = example(cfg)
    for step in batch["windows"][0]["steps"][5:]:
        consumer = next(r for r in step["rows"] if r["rank"] == 10)
        consumer.update(release_ms=110, ready_ms=125, upstream_wait_ms=32, progress_ms=125)
    path = next(p for p in trace(cfg, batch)["paths"] if p["path"][0]["rank"] == 10)
    point = path["path"][0]
    print("consumer wait delta", point["wait_delta_ms"], "producer blocking delta",
          point["blocking_delta_ms"], "difference", point["wait_delta_ms"]-point["blocking_delta_ms"])
    for mode in ("exposed", "hidden", "tie"):
        result = replay(mode)
        print(mode, result["scope"]["status"], result["estimate"])
    result = replay("hidden", graph=False)
    print("hidden without graph", result["scope"]["review_node_uids"], result["cross_checked"])


if __name__ == "__main__":
    review()
