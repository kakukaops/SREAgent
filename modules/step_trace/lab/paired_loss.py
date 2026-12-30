"""Compare the same incidents under 10% progress loss, adding only healthy cohorts."""
from collections import Counter
from concurrent.futures import ProcessPoolExecutor

from .ablation import SEEDS, project
from .acceptance import score
from .blind_worker import run
from .inject import CASES, cluster, inject


def expand(frame, healthy):
    """Preserve original incident timing, communication, placement gaps and local resources."""
    n = len(frame["inventory"])
    if frame["layout"] != healthy["layout"][:len(frame["layout"])] or any(
        asset and asset != healthy["inventory"][i] for i, asset in enumerate(frame["inventory"])
    ):
        raise ValueError("incompatible prefix")
    expanded = dict(frame, layout=healthy["layout"])
    for metric in ("inventory", "frequency", "progress", "phases"):
        expanded[metric] = frame[metric] + healthy[metric][n:]
    for metric in ("pressure", "storage"):
        expanded[metric] = {**healthy[metric], **frame[metric]}
    return expanded


def compare_seed(seed):
    small = cluster(1024)
    healthy, _ = inject(cluster(8192), "healthy", seed)
    counts = Counter()
    for case in CASES:
        frame, key = inject(small, case, seed)
        a, b = [project(f, "progress10", seed) for f in (frame, expand(frame, healthy))]
        if a["progress"] != b["progress"][:len(a["progress"])]:
            raise ValueError("loss pattern changed")
        left, right = run(a), run(b)
        if (left["selected"], left["status"]) != (right["selected"], right["status"]):
            raise AssertionError((seed, case, left, right))
        row = score(key, left)
        counts["pairs"] += 1
        counts["positive"] += bool(key["truth"])
        counts["matched"] += row["matched"]
        counts["extra"] += len(row["extra"])
    return counts


if __name__ == "__main__":
    with ProcessPoolExecutor(max_workers=len(SEEDS)) as pool:
        total = Counter()
        for result in pool.map(compare_seed, SEEDS):
            total.update(result)
    print(dict(total))
