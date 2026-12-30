"""Offline logical mesh. No training runtime dependencies."""
import argparse
import json
from math import prod
from pathlib import Path


def check_partition(groups, n, width):
    if not isinstance(groups, dict) or not groups or any(
        not name or not isinstance(row, list) or len(row) != width
        for name, row in groups.items()
    ):
        raise ValueError("invalid group ID or width")
    members = [r for row in groups.values() for r in row]
    if (len(members) != n or any(type(r) is not int for r in members)
            or set(members) != set(range(n))):
        raise ValueError("expected each rank exactly once per view")


def build(c):
    n, dims, axes = c['world_size'], c['dimensions'], c['slow_to_fast']
    ep = c['ep']
    if (not c['version'] or set(dims) != {'tp','cp','pp','replica','shard'}
            or set(axes) != set(dims) or len(axes) != len(dims)
            or any(type(x) is not int or x < 1 for x in [n, ep, *dims.values()])
            or prod(dims.values()) != n or n % ep or type(c['ep_blocks']) is not bool):
        raise ValueError("invalid dimensions or world size")
    order = list(range(n)) if c['rank_order'] is None else c['rank_order']
    check_partition({'mesh': order}, n, n)
    rows = [{'rank': i, 'candidate_coordinates': {}, 'groups': {},
             'binding': c['bindings'].get(str(i))} for i in range(n)]
    if set(c['bindings']) - set(map(str, range(n))):
        raise ValueError("unknown binding rank")
    views = {}
    stride = 1
    for axis in reversed(axes):
        width = dims[axis]
        groups = {}
        for i, r in enumerate(order):
            rows[r]['candidate_coordinates'][axis] = i // stride % width
            key = i // (stride * width) * stride + i % stride
            groups.setdefault(str(key), []).append(r)
        views[axis] = dict(source='candidate', members=groups)
        stride *= width
    if c['ep_blocks']:
        views['ep'] = dict(source='candidate-blocks', members={
            str(i // ep): order[i:i+ep] for i in range(0, n, ep)})
    for axis, groups in c['runtime_groups'].items():
        check_partition(groups, n, (dims | {'ep': ep})[axis])
        views[axis] = dict(source='provided', members=groups)
    for axis, view in views.items():
        for key, members in view['members'].items():
            for r in members:
                rows[r]['groups'][axis] = key
    return dict(version=c['version'], world_size=n, views=views, ranks=rows,
                missing_views=[] if 'ep' in views else ['ep'])


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('config', type=Path)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    result = build(json.loads(args.config.read_text(encoding='utf8')))
    args.output.write_text(json.dumps(result, ensure_ascii=False), encoding='utf8')
