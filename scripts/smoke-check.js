const fs = require("node:fs");
const vm = require("node:vm");
const assert = require("node:assert/strict");

const html = fs.readFileSync("index.html", "utf8");
const worker = fs.readFileSync("service-worker.js", "utf8");
const manifest = JSON.parse(fs.readFileSync("manifest.json", "utf8"));
const scripts = [...html.matchAll(/<script defer src="([^"]+)"/g)].map(match => match[1]);
const styles = [...html.matchAll(/<link rel="stylesheet" href="([^"]+)"/g)].map(match => match[1]);
const app = scripts.map(file => fs.readFileSync(file, "utf8")).join("\n");
const shell = [...worker.matchAll(/"\.\/([^"]+)"/g)].map(match => match[1]);
const ids = [...html.matchAll(/\bid="([^"]+)"/g)].map(match => match[1]);

assert.ok(scripts.length && shell.length, "Missing app scripts or empty service worker");
assert.equal(new Set(ids).size, ids.length, "Duplicate DOM ids");
const templates = html + app;
for (const [, id] of app.matchAll(/\$\("([^"]+)"\)/g)) {
  assert.ok(templates.includes(`id="${id}"`) || templates.includes(`.id = "${id}"`), `Missing id: ${id}`);
}
for (const file of shell) assert.ok(fs.existsSync(file), `Missing shell file: ${file}`);
assert.ok(manifest.name && manifest.start_url && manifest.icons?.length);
for (const file of [...scripts, ...styles, ...manifest.icons.map(icon => icon.src), "assets/world.js"]) {
  assert.ok(shell.includes(file), `Missing offline asset: ${file}`);
}
new vm.Script(app);
new vm.Script(worker);

const data = vm.runInNewContext([
  fs.readFileSync("js/stations.js", "utf8"),
  fs.readFileSync("js/catalog.js", "utf8"),
  fs.readFileSync("assets/world.js", "utf8"),
  fs.readFileSync("assets/icons.js", "utf8"),
  "({ starterStations, destinations, worldPaths, icons, stationId, normalizeStation, recommend, uniqueStations })",
].join("\n"), { URL });
for (const [, name] of templates.matchAll(/(?:data-icon="|icon\(")([\w-]+)"/g)) {
  assert.ok(data.icons[name], `Missing icon: ${name}`);
}
const stations = data.starterStations;
assert.ok(stations.length > 1);
assert.equal(data.uniqueStations(stations).length, stations.length);
for (const s of stations) {
  assert.ok(data.normalizeStation(s));
  assert.ok(data.worldPaths[s.countrycode], `Missing polygon: ${s.countrycode}`);
  const [city, timeZone, fact] = data.destinations[s.countrycode];
  assert.ok(city && fact && new Intl.DateTimeFormat("ru", { timeZone }));
}
const [first, second] = stations;
const similar = { ...second, tags: first.tags, stationuuid: "match" };
assert.equal(data.recommend([second, first, similar], [first], [])[0], similar);
assert.equal(data.recommend([first], [first], []).length, 0);
for (const url of ["javascript:alert(1)", "file:///etc/hosts", "https://user:pass@example.org", "data:audio/wav,"]) {
  assert.equal(data.normalizeStation({ name: "test", url }), null);
}
console.log(`Smoke checks passed (${stations.length} stations, ${shell.length} shell files, ${scripts.length} scripts)`);
