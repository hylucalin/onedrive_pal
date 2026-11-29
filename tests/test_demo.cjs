const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const context = {window:{}};
vm.createContext(context);
vm.runInContext(fs.readFileSync(path.join(__dirname,'../demo.js'),'utf8'),context);
const {monitor,copy} = context.window.OneDrivePalDemo;
const sample = monitor(), groups = sample.snapshot.groups, all = groups[''];
const children = Object.values(groups).filter(g=>g.path);
assert.equal(children.length,5);
for(const key of ['total_bytes','available_bytes','files','available_files','online_files']) {
  assert.ok(Math.abs(children.reduce((sum,g)=>sum+g[key],0)-all[key])<1,key);
}
assert.ok(Math.abs(all.available_bytes-all.visible_available_bytes-all.cache_bytes)<1);
for(const g of Object.values(groups)) {
  assert.ok(g.available_bytes<=g.total_bytes);
  assert.equal(g.available_files+g.online_files,g.files);
}
assert.equal(sample.snapshot.history.length,31);
assert.equal(sample.snapshot.history.at(-1).groups[''].available_bytes,all.available_bytes);
assert.ok(sample.root.startsWith('/Demo/'));
assert.ok(copy().source.startsWith('/Demo/'));
assert.ok(copy().destination.startsWith('/Demo/'));
assert.ok(!/\/Users\/|@|https?:/i.test(JSON.stringify(sample)));
console.log('Synthetic demo totals, history and privacy checks passed');
