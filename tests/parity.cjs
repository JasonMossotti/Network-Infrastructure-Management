// Run the browser engine on the rows Python saw, and compare every alert it raises.
const assert = require("assert");
const path = require("path");
const engine = require(path.join(__dirname, "..", "templates", "engine.js"));
const { cases, tables, end } = JSON.parse(require("fs").readFileSync(process.argv[2], "utf8"));
const truth = engine.loadTruth((sql) => tables[sql]);
for (const c of cases) {
  const got = engine.classify(engine.evaluate(c.rows, c.alert, end, truth.work), truth.faults, truth.effects, truth.work);
  assert.deepStrictEqual(got.map((i) => [i.key, i.fired, i.cleared, i.fault]), c.want, c.alert.id);
  const counts = { found: 0, repeat: 0, planned: 0, noise: 0 };
  for (const i of got) counts[i.class]++;
  assert.deepStrictEqual(counts, c.by_fired, c.alert.id);
}
console.log(`${cases.length} alerts agree`);
