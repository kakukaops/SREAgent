from modules.cluster_inspection.src.a3_scope import FIELDS
from pathlib import Path
import unittest

from modules.cluster_inspection.src.inspection_catalog import SCOPES, WINDOWS, catalog, selector
from modules.cluster_inspection.src.render_catalog import OUTPUT, render
from modules.observability.src.a3_metric_catalog import COUNTERS, PREFIX
from modules.observability.src.npu_metric_catalog import METRICS


class CatalogTests(unittest.TestCase):
    def test_shared_names_and_reference(self):
        checks = list(catalog())
        self.assertEqual(len({x.name for x in checks}), len(checks))
        self.assertEqual({x.name for x in checks if x.group == "NPU"}, {m.official for m in METRICS} | {k for k,v in FIELDS.items() if v.group=="NPU"})
        path = Path(__file__).resolve().parents[3] / "docs/references/ascend/计算与设备"
        snapshot = (path / "npu-exporter-Prometheus-接口-v26.2.0.md").read_text()
        for metric in METRICS:
            self.assertIn(metric.official, snapshot)
        self.assertEqual({PREFIX+"trend_"+name for name in COUNTERS},
                         {x.name for x in checks if x.source == "A3 趋势回放"})

    def test_scope_and_window(self):
        for check in catalog():
            with self.subTest(metric=check.name):
                self.assertTrue(all((check.rule, check.follow, check.status, check.title, check.source)))
                self.assertIn(check.scope, SCOPES)
                self.assertIn(check.kind, WINDOWS)
                query = selector(check)
                self.assertTrue(query.startswith(check.name + "{"))
                self.assertIn("superpod=" if check.source.startswith("A3 ") else "cluster_id=", query)
                if check.name.endswith("_X"):
                    self.assertNotIn("link=", query)
                    self.assertNotIn("lane=", query)

    def test_conditional_fields_and_sampled_ports(self):
        specs = {x.name: x for x in catalog()}
        self.assertEqual(specs["npu_chip_info_error_code"].kind, "事件")
        self.assertEqual(specs[PREFIX+"trend_crc_errors_total"].scope, "采样端口")
        self.assertEqual(specs[PREFIX+"live_port_link_up"].scope, "交换端口")
        self.assertIn("lane=", selector(specs[PREFIX+"optical_lane_rx_power_dbm"]))

    def test_published_matrix(self):
        self.assertEqual(OUTPUT.read_text(), render())
        self.assertEqual(render().count("<tr data-group="), len(list(catalog())))
