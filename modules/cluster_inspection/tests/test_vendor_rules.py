"""Synthetic boundaries and end-to-end scoped publication of the vendor adaptation."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from modules.cluster_inspection.src import fleet, service, vendor_rules as fd
from modules.cluster_inspection.lab.fleet_budget import fixture

EXAMPLES = Path(__file__).parents[1]/"examples"


def sample(name):
    return json.loads((EXAMPLES/f"vendor-{name}.json").read_text())


def inputs(values, step=15000):
    return {k:[dict(timestamp_ms=i*step, value=v) for i,v in enumerate(series)]
            for k,series in zip(fd.INPUTS, values)}


class VendorTests(unittest.TestCase):
    def setUp(self):
        self.cfg = sample("a3")
        self.item = self.cfg["plans"][0]
        self.plan = self.item["plan"]
        self.spec = self.plan["faultdiag"]
        self.series = [[1500]*4, [90,94,105,98], [90]*4, [240]*4]

    def evaluate(self):
        return fd.frequency(self.spec, inputs(self.series), 45000, 15000)

    def test_temperature_and_threshold(self):
        self.assertEqual(self.evaluate()["reason"], "fd_low_frequency_hot")
        self.series[1][2] = 104
        self.assertEqual(self.evaluate()["reason"], "fd_low_frequency")
        self.series[0][1] = 1600
        self.assertEqual(self.evaluate()["status"], "not_met")
        del self.spec["rated_mhz"]
        self.assertEqual(self.evaluate()["reference"], "tool_fallback")
        self.assertEqual(self.evaluate()["status"], "not_met")
        self.series[0] = [999]*4
        self.assertEqual(self.evaluate()["status"], "candidate")

    def test_incomplete_inputs(self):
        samples = inputs(self.series)
        self.assertEqual(fd.frequency(self.spec, samples, 65000, 15000)["status"], "unknown")
        samples[fd.POWER][1]["timestamp_ms"] += 1
        self.assertEqual(fd.frequency(self.spec, samples, 45000, 15000)["reason"], "fd_unaligned")
        del samples[fd.TEMP]
        self.assertEqual(fd.frequency(self.spec, samples, 45000, 15000)["status"], "unknown")
        self.series[2][1] = 0
        self.assertEqual(self.evaluate()["status"], "unknown")
        self.series[2][1] = 101
        self.assertEqual(self.evaluate()["status"], "unknown")
        samples = inputs(self.series[:1]+[[100]*4,[80]*4,[220]*4], 20000)
        self.assertEqual(fd.frequency(self.spec, samples, 60000, 15000)["reason"], "fd_gap")

    def test_temperature_outside_interval(self):
        series = inputs([[1700,1500,1500,1500,1500], [110,90,90,90,90], [70]*5, [210]*5])
        self.assertEqual(fd.frequency(self.spec,series,60000,15000)["reason"],"fd_low_frequency")

    def test_profile_and_batch_boundaries(self):
        for bad in ({"profile":"A5"}, {"rated_mhz":0}, {"source_ref":""}):
            with self.assertRaises(ValueError):
                fleet.prepare(dict(self.plan,faultdiag=dict(self.spec,**bad)),128)
        self.plan["groups"][0]["metrics"].remove(fd.UTIL)
        with self.assertRaises(ValueError):
            fleet.prepare(self.plan, 128)
        names = ["m"+str(i) for i in range(7)] + list(fd.INPUTS)
        parts = list(fleet.metric_groups(names, True))
        self.assertTrue(any(set(fd.INPUTS) <= set(p) for p in parts))
        self.assertEqual(sorted(sum(parts, [])), sorted(names))

    def test_registered_evidence_and_report(self):
        def fetch(*args):
            response = fixture(set())(*args)
            for row in response.get("data",{}).get("result",[]):
                name = row["metric"]["__name__"]
                row["values"] = [[1767225615+15*i,str(v)] for i,v in enumerate(self.series[fd.INPUTS.index(name)])]
            return response
        self.item["verified_prom"] = True
        with TemporaryDirectory() as temp:
            root=Path(temp)
            path=root/"registry.json"
            path.write_text(json.dumps(self.cfg))
            api=service.Inspections(root/"db","training",path,fetch=fetch)
            try:
                task=api.call(service.START,dict(plan_id="vendor-a3"),"operator")["task_id"]
            finally:
                api.close()
            query=dict(task_id=task)
            summary=api.call(service.SUMMARY,query,"operator")
            self.assertEqual(summary["metric_checks"]["outcomes"]["candidate"], 1)
            evidence=api.call(service.EVIDENCE,dict(query,ref="metric-checks"),"operator")["evidence"]
            self.assertEqual(evidence["faultdiag"]["peak_c"],105)
            self.assertEqual(evidence["basis"],"min_MHz")
            html = api.report(task,"operator").decode()
            self.assertIn("FD-NPU-01",html)
            self.assertIn("低频伴高温",html)

    def test_ber_modes(self):
        x = sample("ber")
        self.assertEqual(fd.network_check(x)["status"], "candidate")
        self.assertEqual(fd.network_check(dict(x,ber=5e-6))["status"], "not_met")
        for v,state in [(5e-6,"delivery_error"),(5e-5,"operations_warning"),(2e-4,"operations_error")]:
            self.assertEqual(fd.network_check(dict(x,mode="default_inspection",ber=v))["status"],state)
        for bad in (dict(verified=False),dict(unit="ppm"),dict(ber=2),dict(ber=float("nan"))):
            with self.assertRaises(ValueError):
                fd.network_check(dict(x,**bad))

    def test_hccn_window_and_duplicates(self):
        x = sample("link")
        rows = x["down_events"]
        self.assertEqual(fd.network_check(x)["status"], "subhealthy")
        first = rows[0]
        rows.extend([first, dict(first,id="d",time_ms=first["time_ms"]+480000),
                     dict(first,id="e",time_ms=first["time_ms"]+fd.DAY_MS)])
        self.assertEqual(fd.network_check(x)["status"],"abnormal")
        rows[-1]["time_ms"] += 1
        self.assertEqual(fd.network_check(x)["count"],4)
        with self.assertRaises(ValueError):
            fd.network_check(dict(x,complete=False))
        rows.append(dict(first,time_ms=1))
        with self.assertRaises(ValueError):
            fd.network_check(x)

    def test_optical_profile_and_unit(self):
        data = sample("optics")
        self.assertEqual(fd.network_check(data)["status"],"low_warning")
        for v,expected in [(-10.1,"low_alarm"),(-10,"low_warning"),(-6.5,"not_met"),(7,"high_warning"),(7.1,"high_alarm")]:
            self.assertEqual(fd.network_check(dict(data,value=v))["status"],expected)
        self.assertEqual(fd.network_check(dict(data,value=-9.5,optics="800G"))["status"],"low_alarm")
        self.assertEqual(fd.network_check(dict(data,value=.3,unit="mW"))["status"],"low_warning")
        for change in (dict(unit="mW"), dict(present=False), dict(optics="NIC"), dict(direction="unknown")):
            with self.assertRaises(ValueError):
                fd.network_check(dict(data,**change))

    def test_source_register_is_current(self):
        from hashlib import sha256
        from modules.cluster_inspection.lab import source_register as register
        from modules.cluster_inspection.src.inspection_catalog import catalog
        meta = register.META
        self.assertEqual({m.name for m in catalog() if m.group == "NPU"}, set(meta["npu"]))
        raw = register.OUTPUT.read_text()
        self.assertEqual(register.render(),raw)
        for spec in catalog():
            self.assertEqual(raw.count(f'data-name="{spec.name}"'),1)
        base = register.ROOT.parents[1]/"docs/references/ascend/计算与设备"
        for name,digest in meta["references"].items():
            self.assertEqual(sha256((base/name).read_bytes()).hexdigest(),digest)
        for src in meta["files"].values():
            self.assertIn(src["sha256"],raw)
        self.assertEqual(raw.count("data-log="),33)

    def test_cannot_mix_dies_or_unverified_series(self):
        values = inputs(self.series)
        keys = {"node_uid":"node-a", "vdie_id":"0"}
        identity = tuple(sorted(keys.items()))
        other = tuple(sorted(dict(keys, vdie_id="1").items()))
        data = {n:{identity:rows} for n,rows in values.items()}
        reports = {n:dict(query_status="complete") for n in fd.INPUTS}
        row = {"labels":keys}
        reports[fd.FREQ]["resources"] = [row]
        data[fd.UTIL] = {other:values[fd.UTIL]}
        fd.attach(self.plan,reports,data)
        self.assertEqual(row["faultdiag"]["reason"], "fd_missing_input")
        data[fd.UTIL] = {identity:values[fd.UTIL]}
        reports[fd.TEMP]["query_status"]="unknown"
        fd.attach(self.plan,reports,data)
        self.assertEqual(row["faultdiag"]["status"], "unknown")
        fd.attach(dict(self.plan,_excluded={("node-a","0")}),reports,data)
        self.assertEqual(row["faultdiag"]["reason"], "fd_unverified_binding_or_load")
