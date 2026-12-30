import json
import unittest
from pathlib import Path

from modules.step_trace.lab.xing.xing_topology import build


class TopologyTest(unittest.TestCase):
    def setUp(self):
        self.c = json.loads((Path(__file__).parents[1] / 'fixtures/xing/config.json').read_text())

    def test_mesh(self):
        data = build(self.c)
        self.assertEqual(data['missing_views'], ['ep'])
        self.assertEqual(data['views']['replica']['members']['0'], [0,256,512,768])
        for axis, view in data['views'].items():
            for row in data['ranks']:
                group = view['members'][row['groups'][axis]]
                self.assertIn(row['rank'], group)
                self.assertEqual(len(group), self.c['dimensions'][axis])

    def test_scale(self):
        self.c['dimensions']['replica'] = 32
        data = build(dict(self.c, world_size=8192, ep_blocks=True))
        self.assertEqual(len(data['views']['ep']['members']), 128)
        self.assertEqual(len(data['ranks']), 8192)
        with self.assertRaises(ValueError):
            build(self.c)

    def test_override(self):
        self.c['rank_order'] = list(reversed(range(1024)))
        self.c['runtime_groups']['tp'] = {'g'+str(i): list(range(i,i+4))
                                           for i in range(0,1024,4)}
        row = build(self.c)['ranks'][0]
        self.assertEqual(row['groups']['tp'], 'g0')
        self.assertEqual(row['candidate_coordinates']['tp'], 3)
        self.c['runtime_groups']['tp']['g0'][0] = 1
        with self.assertRaises(ValueError):
            build(self.c)
