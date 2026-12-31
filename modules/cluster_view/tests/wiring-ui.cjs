// Run with node modules/cluster_view/tests/wiring-ui.cjs. No live service needed.
const assert = require("node:assert/strict");
const {readFileSync} = require("node:fs");
const {join} = require("node:path");
const vm = require("node:vm");
const context = vm.createContext({});
const run = source => vm.runInContext(source, context);
const asset = file => readFileSync(join(__dirname,"../src/ui",file),"utf8");
run(asset("cluster-view.wiring.js"));
run(asset("cluster-view.js").split("\ninit().catch")[0]);
run(`
byNode=new Map();byHost=new Map();chipIndex=new Map();
pod="A3-01"; view="ub";plane=4;
const links=Array.from({length:8},(_,i)=>({
  id:"edge-"+i, pod, plane, segment:"hccs_optical",
  left:{target:"l1",sampled:i===5},right:{target:"l2",sampled:i===5}
}));
const batch=links.map(edge=>({obj:edge.id,edge,pod,plane,kind:"pending"}));
state={scene:"ub-shared",items:[...batch,{obj:"edge-7",pod,plane,kind:"bad"}]};
project();
`);
assert.equal(run('planeMark(pod,plane)'),"bad");
assert.equal(run('rollup(links.map(e=>e.id)).bad'),1);
assert.match(run('linkStrip(pod)'),/6 \/ 8/);
assert.equal(run('linkStrip(pod).match(/data-edge=/g).length'),6);
assert.match(run('linkStrip(pod)'),/data-edge="edge-7"/);
assert.equal(run('expandedLinks=true;linkStrip(pod).match(/data-edge=/g).length'),8);
assert.match(run('routeSegment(links[7],false)'),/对向标记/);
assert.doesNotMatch(run('routeSegment(links[7],true)'),/对向标记/);
assert.equal(run('coverage(links[5])'),"双侧采样");
assert.equal(run('coverage(links[1])'),"仅布线");
assert.equal(run('mode="inspection"; coverage(links[5])'),"双侧采样 · 本窗信号");
assert.equal(run('state.items=[];project();coverage(links[5])'),"双侧采样");
assert.equal(run('coverage({left:{sampled:false},right:{sampled:true}})'),"单侧采样");
console.log("wiring UI tests passed");
run(`
topol={nodes:[{id:"n",slot:"H001",host:"h",pod:"A3-01",leaf:"leaf-01"}],
       spines:["spine-a"],chips:[{pod:"A3-01",plane:4}],
       bundles:[{pod:"A3-01",spine:"spine-a",keys:["up"]}]};
ordered=topol.nodes;
state.items=[{obj:"up",pod:"A3-01",kind:"bad"}];project();
`);
const layers=run("layeredOverview()");
assert.ok(layers.indexOf('class="layer north"')<layers.indexOf('class="layer middle"'));
assert.ok(layers.indexOf('class="layer middle"')<layers.indexOf('class="layer south"'));
assert.match(layers,/1\/1/);
assert.doesNotMatch(layers.split('class="layer south"')[1],/class="bad"/);
run('state.items=[{obj:"ub",pod:"A3-01",plane:4,kind:"bad"}];project()');
const ub=run("layeredOverview()");
assert.doesNotMatch(ub.split('class="layer middle"')[0],/class="bad"/);
assert.match(ub.split('class="layer south"')[1],/class="bad"/);
console.log("Layer separation passed");
