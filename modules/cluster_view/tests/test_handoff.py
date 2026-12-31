"""Site inputs and Nightingale report boundaries."""
from contextlib import closing
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from modules.cluster_inspection.lab.fleet_budget import fixture
from modules.cluster_inspection.src import service
from modules.cluster_view.src import attachment, site_check
from modules.simulation.src import assistant_registry, inspection_data as sim


class Handoff(unittest.TestCase):
    def test_inventory(self):
        example = Path(__file__).parents[1] / "docs/site-example.json"
        data = json.loads(example.read_text())
        self.assertEqual(site_check.check(data)["missing_or_mismatched"], 0)
        data["links"].pop()
        self.assertEqual(site_check.check(data)["missing_or_mismatched"], 1)
        for change in (
            lambda d: d["scope"].update(at_ms=200),
            lambda d: d["members"][1].update(rank=0),
            lambda d: d["devices"][0]["dies"][0].update(backup_die="unknown"),
            lambda d: d["links"].append(d["links"][0]),
        ):
            data = json.loads(example.read_text())
            change(data)
            with self.assertRaises(ValueError):
                site_check.check(data)

    def test_authorized_report(self):
        def fetch(source, path, fields, timeout):
            if source == "es":
                raise OSError
            return fixture(set())(source, path, fields, timeout)

        marker = b"<!--sre-demo-view-v1:"
        with tempfile.TemporaryDirectory() as tmp, patch.object(service.nightingale, "reader", return_value=fetch):
            path = Path(tmp)
            registry = path / "registry"
            registry.write_text(json.dumps(assistant_registry.build()))
            api = service.Inspections(path / "db", sim.NAMESPACE, registry,
                                      fetch=fetch, attachment=attachment)
            try:
                args = dict(plan_id="a3-inspection", start_ms=1767232200000, end_ms=1767232800000)
                task = api.call(service.START, args, "root")["task_id"]
            finally:
                api.close()
            with self.assertRaises(service.ToolError) as error:
                api.report(task, "bob")
            self.assertEqual(error.exception.status, 404)
            self.assertTrue(marker in api.report(task, "root"))
            with closing(api.connect()) as db:
                db.execute("UPDATE inspection_view_versions SET version='other'")
                db.commit()
            self.assertFalse(marker in api.report(task, "root"))
