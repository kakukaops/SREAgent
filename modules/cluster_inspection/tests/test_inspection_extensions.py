"""Replay the ES capture and reject accidental attribution across resources."""
from unittest import TestCase
from modules.cluster_inspection.lab import extended_logs, joint_incident
from modules.cluster_inspection.src import log_library, related_checks, rules, service


class LogLibrary(TestCase):
    def test_captured_library(self):
        summary,records,html=extended_logs.replay()
        self.assertEqual(summary["log_checks"]["decisions"],
                         dict(signal=3,candidate=4,below_limit=8,unknown=4))
        self.assertEqual(summary["log_checks"]["gaps"],dict(missing_denominator=4))
        signals={r["rule"] for r in records if r["decision"]=="signal"}
        self.assertEqual(signals,{family+"-"+code for family,(_,_,codes) in log_library.FAMILIES.items()
                                  for code in codes})
        self.assertEqual({r["rule"] for r in records if r["decision"]=="candidate"},set(log_library.RETRIES))
        for r in records:
            if r["decision"]=="signal":
                self.assertEqual((r["count"],r["forwarded"],r["excluded"]),(1,1,1))
            if r["decision"]=="candidate":
                self.assertEqual((r["requests"],r["history_count"],r["peer_count"]),(100,3,2))
        self.assertIn("SWITCH 0x8130059",html)
        self.assertEqual(set(log_library.FAMILIES),{"switch.active"})

    def test_legacy_controller_source_and_expanded_selectors_rejected(self):
        for name,match in [("bmc.sel",{}),("local",{"component":"iBMC"}),
                           ("local",{"code_family":"bmc.current"})]:
            cfg=extended_logs.config()
            sources=cfg["plans"][0]["log_scan"]["sources"]
            src=log_library.expand(sources[0])
            sources[0]=dict(src,name=name)
            src["rules"][0]["match"].update(match)
            with self.assertRaisesRegex(ValueError,"management controller"):
                service.validate_registry(cfg,"training")

    def test_scope_and_version_required(self):
        for change in (dict(scope="node"),dict(library={"name":"switch.active"}),
                       dict(library={"name":"unknown"}),dict(library={"name":"switch.active","product_version":"*"})):
            cfg=extended_logs.config()
            cfg["plans"][0]["log_scan"]["sources"][0].update(change)
            with self.assertRaises(ValueError):
                service.validate_registry(cfg,"training")


class CrossChecks(TestCase):
    def test_each_pair_and_guards(self):
        for dims,a,da,b,db,_ in related_checks.PAIRS:
            with self.subTest(pair=(a,b)):
                def result(other=None,span=(10,20),side=db,relation="host"):
                    check=related_checks.Related()
                    groups=[]
                    labels=dict.fromkeys(dims,"one")
                    for pos,(key,direction,identity,times) in enumerate([
                            (a,da,labels,(10,20)), (b,side,other or labels,span)]):
                        evidence=dict(ref="log-checks" if direction=="log" else "metric-checks",
                                      start_ms=times[0],end_ms=times[1],position=pos)
                        groups.append(dict(evidence=[evidence],relation=relation))
                        check.add(groups[-1],identity,key,direction)
                    count=check.annotate(groups)
                    self.assertEqual(len(groups),2)
                    return count
                self.assertEqual(result(),2)
                self.assertEqual(result(dict.fromkeys(dims,"two")),0)
                self.assertEqual(result(span=(21,22)),0)
                self.assertEqual(result(side="invalid"),0)
                self.assertEqual(result(relation="unknown"),0)
                if db=="log":
                    self.assertEqual(result(span=(1,30)),0)

    def test_existing_joint_report_retains_links(self):
        info,groups,html=joint_incident.replay()
        self.assertEqual(info["groups"],4)
        self.assertIn("同机读时延偏高与 I/O 重试并存",html)
        self.assertIn("log-checks #",html)
        self.assertEqual(related_checks.direction(dict(metric=rules.CPU_WAIT,decision="candidate",op="le")),"low")
