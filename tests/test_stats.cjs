const {test} = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const path = require("node:path");

const script = fs.readFileSync(path.join(__dirname, "../hugo/assets/js/stats.js"), "utf8");

async function load(response) {
    const elements = new Map();
    let requests = 0;
    const context = vm.createContext({
        document: {getElementById(id) {
            if (!elements.has(id)) elements.set(id, {hidden: false, textContent: ""});
            return elements.get(id);
        }},
        fetch: async url => {
            assert.equal(url, "/api/stats");
            requests++;
            return response;
        },
        AbortSignal,
        console: {error() {}},
    });
    vm.runInContext(script, context);
    await new Promise(resolve => setImmediate(resolve));
    assert.equal(requests, 1);
    assert.equal(elements.get("peco-stats-loading").hidden, true);
    return elements;
}

function summary(empty = false) {
    const timestamp = 1796817600000;
    const metrics = empty
        ? {mean: null, p5: null, median: null, p95: null, min: null, max: null, min_timestamp: null, max_timestamp: null}
        : {mean: 1.25, p5: 0.05, median: 1.5, p95: 3, min: 0, max: 3, min_timestamp: timestamp - 600000, max_timestamp: timestamp};
    return {
        customers_impacted: metrics,
        sample_count: empty ? 0 : 4,
        earliest_reading: empty ? null : timestamp - 600000,
        latest_reading: empty ? null : timestamp,
        generated_at: timestamp,
        window: {start: timestamp - 2592000000, end: timestamp},
    };
}

test("renders numeric values, zero, dates, and a single fetch", async () => {
    const elements = await load({ok: true, json: async () => summary()});
    assert.equal(elements.get("stats-customers_impacted-mean").textContent, "1.25");
    assert.equal(elements.get("stats-customers_impacted-min").textContent, "0");
    assert.equal(elements.get("stats-customers_impacted-p95").textContent, "3.00");
    assert.notEqual(elements.get("stats-latest_reading").textContent, "Unavailable");
    assert.match(elements.get("stats-latest_reading").textContent, /^Dec 9, 2026/);
    for (const metric of ["min", "max"]) {
        assert.notEqual(elements.get(`stats-customers_impacted-${metric}_timestamp`).textContent, "Unavailable");
        assert.match(elements.get(`stats-customers_impacted-${metric}_timestamp`).textContent, /^Dec 9, 2026/);
    }
    assert.equal(elements.get("peco-stats-content").hidden, false);
    assert.equal(elements.get("peco-stats-empty").hidden, true);
});

test("empty windows show unavailable values and the empty message", async () => {
    const data = summary(true);
    const elements = await load({ok: true, json: async () => data});
    assert.equal(elements.get("stats-customers_impacted-mean").textContent, "Unavailable");
    assert.equal(elements.get("stats-latest_reading").textContent, "Unavailable");
    for (const metric of ["min", "max"]) {
        assert.equal(elements.get(`stats-customers_impacted-${metric}_timestamp`).textContent, "Unavailable");
    }
    assert.equal(elements.get("stats-sample_count").textContent, "0");
    assert.equal(elements.get("peco-stats-empty").hidden, false);
});

test("server failures show the error instead of partial statistics", async () => {
    const elements = await load({ok: false, status: 500});
    assert.equal(elements.get("peco-stats-error").hidden, false);
    assert.equal(elements.get("peco-stats-content").hidden, true);
});
