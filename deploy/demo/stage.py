"""Stage only demo runtime files. Never read developer state or customer inputs."""
import sys
import shutil
from pathlib import Path
from deploy.configure import configure

root = Path(__file__).resolve().parents[2]
out = Path(sys.argv[1]).resolve()
upstream = Path(sys.argv[2]).resolve()
out.mkdir(parents=True, exist_ok=True)
shutil.copyfile(upstream/'sreagent-n9e',out/'n9e')
(out/'n9e').chmod(0o755)
shutil.copytree(upstream/'etc',out/'etc')
toml = out/'etc/config.toml'
toml.write_text(configure(toml.read_text()))
patterns = [
    'cluster_view/src/*.py','cluster_view/src/ui/*.*',
    'common/*.py','admin/src/*.py','admin/src/admin_ui/*.*','assistant/src/tools.py',
    'cluster_inspection/src/**/*.py','step_trace/src/**/*.py','step_trace/lab/xing/xing_topology.py','profiling/src/*.py',
    'topology/src/*.py','topology/src/topology_ui/*.*',
    *['observability/src/'+name+'.py' for name in ('a3_metric_catalog','a3_native_logs','a3_switch_telemetry','metric_names','npu_metric_catalog')],
    *['cluster_inspection/lab/'+name+'.py' for name in ('a3_logs','baseline_demo','extended_logs','fleet_budget','log_incident','metric_incident','metric_samples','token_budget')],
    *['simulation/src/'+name+'.py' for name in ('assistant_registry','generate_fault_telemetry','inspect_live','inspection_data','inspection_fabric','targets','inspection_live','inspection_results','live_diagnosis','live_rank_replay','rank_evidence_metrics','rank_window','replay_control')]
]
for pattern in patterns:
    matches=list((root/'modules').glob(pattern))
    if not matches:
        raise ValueError(pattern)
    for p in matches:
        if p.is_symlink() or p.suffix not in ('.py','.html','.css','.js'):
            raise ValueError(p)
        target=out/p.relative_to(root)
        target.parent.mkdir(parents=True,exist_ok=True)
        shutil.copyfile(p,target)
fixture=Path("modules/step_trace/fixtures/xing/config.json")
(out/fixture).parent.mkdir(parents=True,exist_ok=True)
shutil.copyfile(root/fixture,out/fixture)
for f in ('bootstrap.py','offline_model.py','verify.py','start.py'):
    shutil.copyfile(root/'deploy/demo'/f,out/f)
