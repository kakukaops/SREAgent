"""Control for size: keep the first 1024 ranks identical, append healthy complete cohorts."""
from .blind_worker import run
from .inject import cluster, inject


def paired_frames():
    mesh = cluster(8192)
    base, _ = inject(mesh, "healthy", 41)
    # One reproducible, resource-backed slowdown, independent of the RNG's target selection.
    base["progress"][0][5:] = [165, 165, 165]
    for values in base["phases"][0]:
        values[0] += 45
    base["frequency"][0] = 950
    base["durations"][5:] = [245, 245, 245]
    base["times"][5:] = [base["times"][4] + 245*i for i in (1, 2, 3)]
    smaller = cluster(1024)
    small = dict(base, layout=smaller["cp"], inventory=smaller["assets"],
                 progress=base["progress"][:1024], phases=base["phases"][:1024],
                 frequency=base["frequency"][:1024])
    if small["layout"] != base["layout"][:32] or small["inventory"] != base["inventory"][:1024]:
        raise ValueError("mismatched cohort or placement")
    for metric in ("pressure", "storage"):
        small[metric] = {row[1]: base[metric][row[1]] for row in small["inventory"]}
    return small, base


def compare():
    frames = paired_frames()
    checks = []
    for name, ranks in (("全部可比", ()), ("其他组 R1023 缺两步", (1023,)),
                        ("故障 R0 缺两步", (0,)), ("其他四组 R896–1023 缺两步", range(896, 1024))):
        results = []
        for frame in frames:
            progress = list(frame["progress"])
            for rank in ranks:
                progress[rank] = progress[rank][:6] + [None, None]
            report = run(dict(frame, progress=progress))
            results.append({k: report[k] for k in ("status", "selected", "comparable")})
        checks.append(dict(label=name, results=results))
    return checks


if __name__ == "__main__":
    for check in compare():
        print(check)
