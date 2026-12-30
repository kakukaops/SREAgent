"""Synthetic node_exporter inputs and site policy, for the disposable lab only."""

# Per-second change, comparison, example limit. One rate deliberately crosses.
EXAMPLES = {
    "host": ({"node_uid":"node-a"}, {
        "node_memory_MemAvailable_bytes": (2048, 0, "lt", 1024),
        "node_memory_MemTotal_bytes": (4096, 0, "ne", 4096),
        "node_vmstat_oom_kill": (0, 0, "gt", 0),
        "node_pressure_memory_waiting_seconds_total": (0, .01, "gt", .5),
        "node_pressure_io_waiting_seconds_total": (0, .02, "gt", .5),
    }),
    "nic": ({"node_uid":"node-a","device":"eth0"}, {
        f"node_network_{direction}_{kind}_total": (0, step, "gt", limit)
        for direction in ("receive","transmit")
        for kind,step,limit in (("errs",0,0),("drop",0,0),("bytes",100,10000))
    }),
    "disk": ({"node_uid":"node-a","device":"sda"}, {
        "node_disk_writes_completed_total": (0, 1, None, None),
        "node_disk_write_time_seconds_total": (0, .05, "gt", .025),
        "node_disk_io_now": (1, 0, "gt", 10),
    }),
    "fs": ({"node_uid":"node-a","mountpoint":"/training"}, {
        "node_filesystem_avail_bytes": (4096, 0, "lt", 1024),
        "node_filesystem_readonly": (0, 0, "ne", 0),
    }),
}


def metrics(tick):
    for labels, series in EXAMPLES.values():
        keys = dict(labels, cluster="lab", origin="synthetic")
        keys["host_uid"] = keys.pop("node_uid")
        tags = ",".join(f'{k}="{v}"' for k, v in keys.items())
        for name, (initial, change, _, _) in series.items():
            yield f"{name}{{{tags}}} {initial+tick*change}\n"


def extend(item):
    thresholds = {}
    item["budget"]["prom_requests"] = 18
    item["site_mapping"]["labels"].update(device="device", mountpoint="mountpoint")
    for profile, (labels, series) in EXAMPLES.items():
        item["snapshot"]["capabilities"][profile] = list(series)
        item["snapshot"]["assets"].append(dict(profile=profile, labels=labels))
        item["plan"]["groups"].append(dict(inventory=[labels], metrics=list(series)))
        for name, (_, _, op, limit) in series.items():
            item["site_mapping"]["metrics"][name] = {"name":name}
            if op:
                thresholds[name] = dict(op=op, limit=limit, consecutive=1)
    item["plan"]["policy"] = dict(revision="synthetic-only", thresholds=thresholds)
