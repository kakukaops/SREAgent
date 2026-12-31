"""Local administration uses the configured filesystem scope without a login."""
from http.server import ThreadingHTTPServer
import gzip
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
import unittest
from urllib.request import Request, urlopen

from modules.admin.src.profile_admin import Handler, ProfileAdmin
from modules.cluster_inspection.lab.library_demo import entry
from modules.cluster_inspection.src.publication import Publication


class AdminTests(unittest.TestCase):
    def test_read_preview_and_publish_without_credentials(self):
        with TemporaryDirectory() as directory, ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
            root = Path(directory)
            (root/"captures").mkdir()
            server.admin = ProfileAdmin(root/"captures", root/"profiles", "training")
            server.local_demo = False
            server.admin.publication = Publication(root, "training")
            base = f"http://127.0.0.1:{server.server_port}"
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()

            def post(name, **data):
                request = Request(base+"/api/inspection-"+name, data=json.dumps(data).encode(),
                                  headers={"Content-Type":"application/json", "Origin":base})
                with urlopen(request, timeout=5) as response:
                    return json.load(response)
            try:
                for path in ("/", "/inspection.html", "/handoff.html"):
                    with urlopen(base+path, timeout=5) as response:
                        self.assertNotIn(b'type="password"', response.read())
                current = post("read")
                self.assertEqual(len(current["library"]), 162)
                content = json.dumps(dict(namespace="training",plans=[entry()]))
                data = dict(base=current["base"],content=content)
                checked = post("preview", **data)
                self.assertEqual(checked["preview"][0]["thresholds"], 16)
                post("publish", revision=checked["revision"], reason="test", **data)
                self.assertEqual(post("read")["content"],content)
            finally:
                server.shutdown()
                thread.join()

    def test_demo_navigation_and_combined_routes(self):
        from unittest.mock import patch
        from urllib.error import HTTPError
        from modules.simulation.src.inspection_live import InspectionSimulation
        with TemporaryDirectory() as tmp, ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
            root = Path(tmp)
            for directory in ("captures", "control", "original"):
                (root/directory).mkdir()
            admin = ProfileAdmin(root/"captures", root/"profiles", "sre-demo", replay_directory=root/"original")
            admin.publication = Publication(root, "training")
            admin.simulation = InspectionSimulation(root/"control")
            server.local_demo = True
            server.admin = admin
            base = f"http://127.0.0.1:{server.server_port}"
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()

            def post(action, **args):
                return urlopen(Request(base+"/api/sim-"+action, data=json.dumps(args).encode(),
                                       headers={"Content-Type":"application/json", "Origin":base}), timeout=4)
            try:
                home = urlopen(base).read().decode()
                for page in ("simulation", "inspection"):
                    self.assertIn(f'id="{page}" href="{page}.html"', home)
                    self.assertIn('href="/"', urlopen(base+"/"+page+".html").read().decode())
                self.assertNotIn('id="sim-case"', home)
                self.assertNotIn('id="replay"', home)
                self.assertIn('id="inspection-sim" aria-', urlopen(base+"/simulation.html").read().decode())
                self.assertEqual(len(json.load(post("status"))["scenes"]), 26)
                self.assertEqual(json.load(post("inject", fault="mixed"))["fault"], "mixed")
                self.assertFalse(admin.replay.status()["running"])
                self.assertFalse(json.load(post("stop"))["running"])
                self.assertEqual(urlopen(base+"/api/sim-metrics").read(), b"")
                self.assertTrue(json.load(post("start"))["running"])
                self.assertEqual(json.load(post("inject", fault="healthy"))["fault"], "healthy")
                with patch.object(admin.simulation.publisher, "write"):
                    self.assertIn(b"sre_inspection_log_delivery_ok 1", urlopen(base+"/api/sim-metrics").read())
                with patch.dict("os.environ", {"SRE_ADMIN_PC_SAMPLING":"1"}):
                    discovery = base+"/api/pc-sim-targets"
                    fixtures = base+"/api/pc-fixture-targets"
                    self.assertEqual(json.load(urlopen(fixtures)), [{"targets":["127.0.0.1:18088"]}])
                    (root/"control-static").mkdir()
                    cold = InspectionSimulation(root/"control-static", autostart=False)
                    self.assertEqual(cold.metrics(), b"")
                    self.assertFalse(cold.update("sim-status", {})["running"])
                    cold.control.write(cold.control.state_file,dict(cold.control.read(),pc_interval=10))
                    self.assertEqual(cold.control.pc_interval(),60)
                    self.assertFalse(cold.update("sim-status", {})["running"])
                    cold.set_interval(5)
                    with patch("modules.simulation.src.inspection_live.time",return_value=220):
                        for stamp in range(100000,220001,5000):
                            cold.observe_warmup(stamp,5,"healthy",None)
                        warm=cold.sampling_status()
                        self.assertEqual((warm["warmup_seconds"],warm["healthy_samples"]),(120,25))
                        cold.observe_warmup(220000,5,"healthy","sim-node-01")
                        self.assertEqual(cold.sampling_status()["healthy_samples"],1)
                        cold.observe_warmup(220000,5,"ecc","sim-node-01")
                        self.assertEqual(cold.sampling_status()["healthy_samples"],0)
                    def interval():
                        row, = json.load(urlopen(discovery))
                        self.assertEqual(row["targets"], [f"127.0.0.1:{server.server_port}"])
                        return row["labels"]["__scrape_interval__"]
                    self.assertEqual(interval(), "60s")
                    self.assertEqual(json.load(post("interval", seconds=5))["interval"], 5)
                    self.assertEqual(interval(), "5s")
                    self.assertEqual(InspectionSimulation(root/"control").control.pc_interval(), 5)
                    for invalid_value in (1,10,True,None,"5"):
                        with self.assertRaises(HTTPError) as invalid:
                            post("interval", seconds=invalid_value)
                        self.assertEqual(invalid.exception.code, 400)
                    self.assertEqual(interval(), "5s")
                    post("stop").close()
                    self.assertEqual(json.load(urlopen(discovery)), [])
                    self.assertEqual(json.load(urlopen(fixtures)), [])
                    self.assertEqual(urlopen(base+"/api/sim-metrics?compact=1").read(), b"")
                    self.assertTrue(json.load(urlopen(base+"/api/cluster-view/topology"))["nodes"])
                    post("start").close()
                    self.assertEqual(interval(), "5s")
                    post("interval", seconds=60).close()
                    self.assertEqual(interval(), "60s")
                with patch.dict("os.environ", {"SRE_ADMIN_PC_SAMPLING":"0"}):
                    self.assertNotIn("interval", json.load(post("status")))
                    with self.assertRaises(HTTPError) as disabled:
                        post("interval", seconds=10)
                    self.assertEqual(disabled.exception.code, 404)
                    with self.assertRaises(HTTPError):
                        urlopen(discovery)
                body = b"sample 1\n" * 100
                with patch.object(admin.simulation, "metrics", return_value=body):
                    for suffix, encoding, compress in (("?compact=1", "gzip", True),
                                                        ("?compact=1", "gzip;q=0", False),
                                                        ("", "gzip", False)):
                        req = Request(base+"/api/sim-metrics"+suffix, headers={"Accept-Encoding":encoding})
                        with urlopen(req) as response:
                            data = response.read()
                            self.assertEqual(response.headers.get("Content-Encoding"), "gzip" if compress else None)
                            self.assertEqual(gzip.decompress(data) if compress else data, body)
                with patch("modules.simulation.src.inspect_live.run", return_value=({}, b"<html>test</html>")):
                    with post("report", seconds=150) as reply:
                        self.assertIn("inspection-150s.html", reply.headers["Content-Disposition"])
                        self.assertEqual(reply.read(), b"<html>test</html>")
                with self.assertRaises(HTTPError) as rejected:
                    post("report", seconds=999)
                self.assertEqual(rejected.exception.code, 400)
                server.local_demo = False
                admin.replay = None
                self.assertIn('id="simulation" hidden', urlopen(base).read().decode())
                for path in ("/simulation.html", "/api/sim-metrics"):
                    with self.assertRaises(HTTPError) as missing:
                        urlopen(base+path)
                    self.assertEqual(missing.exception.code, 404)
            finally:
                server.shutdown()
                thread.join()
