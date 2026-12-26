// Offline regression tests. Run with node tools/test_campus_capacity.mjs.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { runInNewContext } from 'node:vm';

const html = readFileSync(new URL('../docs/campus-capacity.html', import.meta.url), 'utf8');
const scripts = [...html.matchAll(/<script id="(\w+)">([\s\S]*?)<\/script>/g)];
assert.deepEqual(scripts.map(m => m[1]), ['model', 'view']);
const { forecast, month, modes, peakMinute, solPrice, p95 } = runInNewContext(
  scripts[0][2] + '\n;({forecast,month,modes,peakMinute,solPrice,p95})'
);
const fields = [...html.matchAll(/<input [^>]*name="(\w+)"[^>]*value="([\d.]+)"/g)]
  .map(([,name,defaultValue]) => ({
    name, defaultValue, value:defaultValue, get valueAsNumber() { return Number(this.value); }
  }));
const p = Object.fromEntries(fields.map(f => [f.name, f.valueAsNumber]));
const estimate = (extra = {}) => forecast({...p, ...extra});
const close = (a,b) => assert.ok(Math.abs(a-b) < 1e-6, [a,b].join(' vs '));
assert.equal(fields.length, new Set(fields.map(f => f.name)).size);
close(solPrice(272000,1000), .6094);
close(solPrice(272001,1000), 1.2133044);
assert.equal(peakMinute(new Map([[0,1],[59999,2],[60000,3]])), 5);
assert.equal(p95(Array.from({length:20}, (_,i) => 20-i)), 19);

const base = estimate();
const c = base.cost;
assert.deepEqual([c.runs,c.city,c.personal,c.gb,c.read], [1200,250,100,175,105]);
close(c.total, 1984.0799);
close(c.floor, 147.721176);
close(c.workers.always, 122.721176);
close(c.workers.perJob, 11.3392006);
close(c.workers.difference, 111.3819754);
assert.equal(c.workers.overflow,false);
const slower = estimate({startup:120});
close(slower.cost.workers.perJob,12.5997722667);
assert.equal(slower.cost.total,c.total);
assert.equal(slower.lineup.ready,base.lineup.ready);
assert.equal(slower.cost.workers.always,c.workers.always);
const short = {students:1,repeat:0,personal:100,cities:0,imageSeconds:1,photos:0,sol:1,startup:0};
// A 61-second profile and a one-second image, each with its own IPv4 address.
close(estimate(short).cost.workers.perJob,(61*.0543704+60*.0296852)/3600);
close(estimate({...short,imageSeconds:61}).cost.workers.perJob,(61*.0543704+61*.0296852)/3600);
assert.equal(estimate({students:100000}).cost.workers.overflow,true);
assert.equal(estimate({personal:100,imageSeconds:3600}).cost.workers.overflow,true);
assert.deepEqual([base.mean,base.steady,base.lineup.wait,base.lineup.ready,base.lineup.last],
  [537,22,0,690,2454]);
assert.deepEqual([...base.quotas], [771600,52200,1620000,27000]);
assert.equal(base.warm.ready,11418);
assert.equal(base.instant.ready,1530);
assert.equal(estimate({personal:100}).personal.ready,4032);
const custom = estimate(modes.custom);
assert.equal(custom.personal.ready,120);
assert.equal(custom.lineup.last,base.lineup.last);
close(custom.cost.total,2416.0799);
close(estimate({personal:300}).cost.total,3376.0799);
close(estimate({personal:100,repeat:100}).cost.total,3292.4015);
assert.deepEqual([...estimate({window:0}).quotas],[7465200,262200,7920000,132000]);
const heavy = estimate(modes.heavy);
close(heavy.cost.total,5316.8975);
assert.equal(heavy.lineup.ready,1836);
assert.equal(heavy.steady,46);
const crowd = estimate(modes.crowd);
assert.equal(crowd.steady,null);
assert.equal(crowd.lineup.last,24720);
assert.equal(crowd.lineup.ready,23520);
assert.equal(crowd.cost.total,base.cost.total);
const none = month({...p,activation:0});
assert.equal(none.total,p.fixed);
assert.equal(none.workers.perJob,0);
assert.equal(none.workers.difference,c.workers.always);
assert.equal(none.fusion+none.vision+none.blind+none.art,0);
const bare = estimate({photos:0, uploaded:0, cities:0, personal:0, event:1, largePct:0});
assert.equal(bare.lineup.ready,360);
assert.equal(bare.cost.vision + bare.cost.extra + bare.personal.count + bare.shared.ready,0);
assert.deepEqual([...bare.quotas], [330000,13800,0,0]);
assert.equal(estimate({photos:101,event:1}).lineup.ready,420);
assert.equal(estimate({photos:100,event:1}).lineup.ready,390);
assert.equal(estimate({event:100}).lineup.ready,1086);
assert.equal(estimate({window:480,workers:2}).lineup.wait,0);
assert.equal(estimate({repeat:0}).cost.art,c.art);
assert.equal(estimate({personal:200,imageSeconds:900}).lineup.ready,base.lineup.ready);

// Exercise the embedded view and each button using just the DOM methods it needs.
const element = () => ({
  addEventListener(type, handler) { this[type] = handler; },
  setAttribute(key,value) { this[key] = value; }
});
const buttons = [...html.matchAll(/data-mode="(\w+)"/g)].map(([,mode]) => ({...element(),dataset:{mode}}));
const dom = Object.fromEntries([...html.matchAll(/ id="(\w+)"/g)].map(([,key]) => [key,element()]));
dom.inputs.checkValidity = () => fields.every(f => f.value !== '');
dom.inputs.querySelectorAll = () => fields;
dom.presets.querySelectorAll = () => buttons;
runInNewContext(scripts[0][2] + '\n' + scripts[1][2], {document:{getElementById:id => dom[id]}});
assert.equal(dom.total.textContent,'$1,984');
assert.match(dom.workerComparison.innerHTML,/No jobs.*\$122\.72.*\$0\.00.*Your cohort.*\$11\.34.*\$111\.38 less/);
fields.find(f => f.name === 'startup').value='120';
dom.inputs.input();
assert.match(dom.workerComparison.innerHTML,/\$12\.60/);
assert.equal(dom.total.textContent,'$1,984');
fields.find(f => f.name === 'activation').value='0';
dom.inputs.input();
assert.match(dom.workerComparison.innerHTML,/Your cohort.*\$0\.00.*\$122\.72 less/);
for (const b of buttons.reverse()) {
  b.click();
  assert.equal(b['aria-pressed'],'true');
  assert.equal(dom.results.hidden,false);
  assert.doesNotMatch(dom.costs.innerHTML + dom.waves.innerHTML + dom.tokens.innerHTML +
    dom.workerComparison.innerHTML + dom.workerNote.textContent,/NaN|undefined|Infinity/);
  assert.equal(dom.total.textContent,'$'+Math.round(estimate(modes[b.dataset.mode]).cost.total).toLocaleString('en-US'));
}
const photos = fields.find(f => f.name === 'photos');
for (const bad of ['', '2000']) {
  photos.value = bad;
  dom.inputs.input();
  assert.equal(dom.results.hidden,true);
}
photos.value = '0';
dom.inputs.input();
assert.equal(dom.results.hidden,false);
console.log('Campus capacity passed pricing, idle worker, quota, queue, four scenario and form checks.');
