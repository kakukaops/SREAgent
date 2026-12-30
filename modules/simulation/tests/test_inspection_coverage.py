"""Check the actual exported A3 fixture, not the dashboard's representative rows."""
import json

from modules.cluster_inspection.src.coverage_check import check_coverage
from modules.observability.src.a3_metric_catalog import PREFIX
from modules.simulation.src.a3_fabric_telemetry import generate


def test_dynamic_crc_covers_only_sampled_switch_endpoints(tmp_path):
    root = tmp_path / "fabric"
    generate(root)
    ports = [dict(row, cluster_id="lab") for row in json.loads((root / "a3-live-ports.json").read_text())]
    metric = PREFIX + "trend_crc_errors_total"
    # Use a single synthetic observation time, not a production scrape.
    samples = [dict(metric=metric, labels=dict(row["labels"], cluster_id="lab"),
                    timestamp_ms=100, value=row["incident"])
               for row in json.loads((root / "a3-fabric-trends.json").read_text())
               if row["metric"] == metric and row["labels"]["scenario"] == "healthy"]
    report = check_coverage(ports, samples, metric=metric, identity=("cluster_id", "superpod", "device", "port"),
                            start_ms=90, end_ms=100, query_status="complete")
    assert report["expected"] == 55424
    assert report["counts"] == {"observed": 16, "missing": 55408}
    assert report["rejected"] == {"outside_inventory": 4}
    assert not report["complete"]

    # The expected set comes from the independent selection plan, never from samples.
    selected = json.loads((root / "selected-links.json").read_text())
    endpoints = {(link["superpod"], link[side]["device"], link[side]["port"])
                 for links in selected.values() for link in links for side in ("left", "right")}
    planned = [port for port in ports if (port["superpod"], port["device"], port["port"]) in endpoints]
    assert len(planned) == 16

    def audit(rows, status):
        return check_coverage(planned, rows, metric=metric, identity=("cluster_id", "superpod", "device", "port"),
                              start_ms=90, end_ms=100, query_status=status)

    assert audit(samples, "complete")["counts"] == {"observed": 16}
    missing = [s for s in samples if s["labels"]["link_id"] != planned[0]["link_id"]
               or s["labels"]["device"] != planned[0]["device"]]
    assert audit(missing, "complete")["counts"] == {"observed": 15, "missing": 1}
    assert audit(missing, "truncated")["counts"] == {"observed": 15, "truncated": 1}
    assert audit(missing, "unknown")["counts"] == {"observed": 15, "unknown": 1}
