"""Local administrator-only inventory and budget check. Never contacts a data source."""
import argparse
import os
from pathlib import Path

from . import batch, fleet, inventory, service


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("registry", type=Path)
    parser.add_argument("namespace")
    parser.add_argument("plan_id")
    parser.add_argument("omissions", type=Path, help="New private JSONL file for detailed omissions")
    args = parser.parse_args()
    plans = service.registry(args.registry, args.namespace)
    if args.plan_id not in plans:
        parser.error("unknown plan")
    item, _, _, queries, validated = plans[args.plan_id]
    budget = fleet.Budget(**item["budget"])
    _, jobs, _, _ = fleet.prepare(item["plan"], budget.size)
    schedule = service.Schedule(item, jobs)
    with os.fdopen(os.open(args.omissions, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as output:
        preview = inventory.preview(item["plan"], jobs, budget, item.get("site_mapping"), item.get("snapshot"),
                                    schedule=schedule, emit=lambda row: output.write(batch.encode(row) + b"\n"))
    preview.update(validated)
    preview["domains"] = service.domain_coverage.plan_counts(item, schedule)
    print(batch.encode(dict(scope="snapshot" if "snapshot" in item else "plan_only",
                            planned_queries=queries, preflight=preview)).decode())


if __name__ == "__main__":
    main()
