"""Regressions for the 4 × 256 inventory and reduced fixture."""
from unittest import TestCase
from unittest.mock import patch

from modules.cluster_view.src import api
from modules.cluster_view.src.inventory import Inventory, fabric, inventory


class WiringViews(TestCase):
    def setUp(self):
        self.inv = inventory()

    def query(self, name, **params):
        status, data = api.query(name, dict(params, version=self.inv.version), None, None)
        self.assertEqual(status, 200)
        return data

    def test_chips_are_not_device_groups(self):
        per_pod = 32 if fabric.FULL else 3
        seen = set()
        for chip in self.inv.overview["chips"]:
            info = self.query("detail", id=chip["id"])
            self.assertEqual(info["total"], per_pod)
            self.assertEqual(len({e["left"]["device"] for e in info["edges"]}), per_pod)
            for e in info["edges"]:
                self.assertNotIn(e["id"], seen)
                seen.add(e["id"])
                self.assertEqual(e["right"]["target"], chip["id"])
                self.assertEqual(e["right"]["device"], chip["group"])
                self.assertEqual(e["right"]["chip"], chip["index"]+1)
                self.assertEqual(e["plane"], chip["plane"])
                self.assertEqual(e["left"]["sampled"], chip["index"]==5)
                self.assertEqual(e["right"]["sampled"], chip["index"]==5)
        self.assertEqual(len(seen), len(fabric.NODES)*7*16)
        group = self.query("detail", id="A3-01/l2-p4-cage03")
        self.assertEqual(group["total"], per_pod*2)
        self.assertEqual({e["right"]["chip"] for e in group["edges"]},{5,6})

    def test_all_adjacent_links_and_page(self):
        rows = self.query("detail", id=fabric.HOSTS[0]+"/l1-p4")["edges"]
        self.assertEqual(sum(e["segment"]=="hccs_optical" for e in rows), 16)
        self.assertEqual(sum(e["segment"]=="hccs_electrical" for e in rows), 8)
        leaf = self.query("detail",id="A3-01-leaf-01")
        self.assertEqual(leaf["total"],34 if fabric.FULL else 26)
        if fabric.FULL:
            page = self.query("detail",id="A3-01-leaf-01",offset="32")
            self.assertEqual(leaf["edges"]+page["edges"],leaf["adjacent"])
        self.assertEqual(self.query("detail",id="sim-roce-spine-a")["total"],32 if fabric.FULL else 2)

    def test_removed_uplink_changes_both_bundle_and_route(self):
        removed = self.inv.uplinks["A3-01-leaf-01"]["sim-roce-spine-a"]
        edges = [e for key,e in self.inv.links.items() if key!=removed]
        ports = [p for p in fabric.ports() if self.inv.endpoints[p.identity]!=removed]
        self.inv = Inventory(edges,ports,fabric.NODES,fabric.HOSTS)
        with patch.object(api,"inventory",return_value=self.inv):
            bundles = self.query("topology")["bundles"]
            keys = [key for b in bundles if b["pod"]=="A3-01" and b["spine"]=="sim-roce-spine-a" for key in b["keys"]]
            self.assertEqual(len(keys),7 if fabric.FULL else 0)
            result = self.query("paths",src=fabric.HOSTS[0]+"/npu-0",
                                dst=fabric.HOSTS[3]+"/npu-7",network="roce",plane="4")
            self.assertEqual(len(result["paths"]),1)
            self.assertEqual(result["paths"][0][1]["right"]["device"],"sim-roce-spine-b")
