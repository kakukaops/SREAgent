from unittest import TestCase
from modules.cluster_view.src.inventory import inventory, Inventory, fabric
from modules.cluster_view.src.paths import paths


class Wiring(TestCase):
    def test_inventory(self):
        inv = inventory()
        self.assertEqual(len(inv.endpoints), 2*len(inv.links))
        self.assertEqual(len(inv.hosts), len(fabric.HOSTS))
        self.assertEqual(inv.pods["sim-node-04"],"A3-02")
        for p in fabric.ports():
            self.assertIn(p.identity, inv.endpoints)
        if fabric.FULL:
            self.assertEqual((len(inv.links),len(inv.sample)),(22592,3840))
        with self.assertRaises(ValueError):
            Inventory(fabric.links()[:1]*2, [], fabric.NODES, fabric.HOSTS)
        with self.assertRaises(ValueError):
            Inventory([], [], fabric.NODES, fabric.HOSTS)

    def test_routes(self):
        inv=inventory()
        a,b,c=(fabric.HOSTS[i]+"/npu-0" for i in [0,1,3])
        self.assertEqual(len(paths(inv,a,c,"roce",4)["paths"]),2)
        self.assertEqual(len(paths(inv,a,b,"roce",4)["paths"][0]),2)
        self.assertFalse(paths(inv,a,c,"ub",4)["paths"])
        optical=paths(inv,a,b,"ub",4)["paths"]
        self.assertEqual(len(optical),16)
        for row in optical:
            self.assertEqual(row[1]["right"]["chip"],row[2]["right"]["chip"])
            self.assertEqual({e["plane"] for e in row},{4})
        self.assertEqual(len(paths(inv,a,a[:-1]+"1","ub",1)["paths"][0]),2)
        self.assertEqual(len(paths(inv,"sim-node-01",b,"roce",1)["access"]),9)
        with self.assertRaises(KeyError):
            paths(inv,"unknown",b,"roce",4)

    def test_server_routes(self):
        inv=inventory()
        a,b,c=fabric.NODES[0],fabric.NODES[1],fabric.NODES[3]
        for plane in range(1,8):
            for src,dst,hops in [(a,b,2),(a,inv.hosts[b]+"/npu-5",3),
                                 (inv.hosts[a]+"/npu-6",b,3)]:
                route=paths(inv,src,dst,"ub",plane)
                self.assertEqual(len(route["paths"]),16)
                for row in route["paths"]:
                    self.assertEqual(len(row),hops)
                    current=route["start"]
                    for j,edge in enumerate(row):
                        start,end=("left","right") if j<route["forward"] else ("right","left")
                        self.assertEqual(current,edge[start]["device"])
                        current=edge[end]["device"]
                        self.assertEqual(edge["plane"],plane)
                    self.assertEqual(current,inv.hosts[b]+f"/l1-p{plane}" if dst==b else dst)
        self.assertFalse(paths(inv,a,c,"ub",4)["paths"])
        self.assertFalse(paths(inv,a,inv.hosts[a]+"/npu-4","ub",4)["paths"])
