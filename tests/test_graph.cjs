const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const {test} = require('node:test');

const graph = vm.createContext({Intl, Date});
vm.runInContext(fs.readFileSync('hugo/assets/js/graph.js', 'utf8'), graph);
const origin = Date.parse('2026-12-01T12:00:00Z');
const minute = 60000;
const reading = (minutes, customers = 100, outages = 5) => ({
    PecoDateTime: new Date(origin + minutes * minute).toISOString(),
    customers_outages: customers,
    outages,
});
const process = (readings, now) => graph.updateGraphProcessData(readings, origin + now * minute);

test('normal readings and the exact 20-minute boundary remain connected', () => {
    const data = process([reading(0), reading(10), reading(30)], 50);
    assert.equal(data.gaps.length, 0);
    assert.equal(data.datasets[0].data.length, 3);
    const options = graph.updateGraphGetOptions(data);
    assert.equal(options.scales.x.type, 'linear');
    assert.equal(options.scales.x.max, origin + 30 * minute);
    assert.equal(options.plugins.subtitle.display, false);
});

test('two-hour gap breaks both lines without changing readings or y bounds', () => {
    const readings = [reading(0), reading(120, 102, 6)];
    const before = JSON.stringify(readings);
    const data = process(readings, 120);
    assert.equal(JSON.stringify(readings), before);
    assert.equal(data.gaps.length, 1);
    assert.equal(data.gaps[0].start, origin + 20 * minute);
    assert.equal(data.gaps[0].end, origin + 120 * minute);
    for (const dataset of data.datasets) {
        assert.equal(dataset.spanGaps, false);
        assert.equal(dataset.data[1].y, null);
        assert.equal(dataset.data[1].x, origin + 20 * minute);
        assert.equal(dataset.data[2].x, origin + 120 * minute);
    }
    const options = graph.updateGraphGetOptions(data);
    assert.equal(options.scales.y.suggestedMin, 95);
    assert.equal(options.scales.y.suggestedMax, 107);
    assert.equal(options.plugins.subtitle.display, true);
    assert.match(options.plugins.subtitle.text, /No fresh data/);
});

test('ongoing stale interval extends to now, including with just one reading', () => {
    const data = process([reading(0)], 120);
    assert.equal(data.datasets[0].data.length, 1);
    assert.equal(data.gaps[0].start, origin + 20 * minute);
    assert.equal(data.gaps[0].end, origin + 120 * minute);
    assert.equal(graph.updateGraphGetOptions(data).scales.x.max, origin + 120 * minute);
});

test('multiple gaps are independent and empty data creates no stale interval', () => {
    const data = process([reading(0), reading(120), reading(130), reading(180)], 210);
    assert.equal(data.gaps.length, 3);
    assert.equal(data.gaps[1].start, origin + 150 * minute);
    assert.equal(data.gaps[2].start, origin + 200 * minute);
    const empty = process([], 120);
    assert.equal(empty.gaps.length, 0);
    assert.equal(graph.updateGraphGetOptions(empty).plugins.subtitle.display, false);
});

test('shading uses timestamp positions and restores the drawing context', () => {
    const data = process([reading(0), reading(120)], 120);
    const rectangles = [];
    let restored = false;
    graph.graphGapPlugin(data).beforeDraw({
        ctx: {
            save() {}, beginPath() {}, rect() {}, clip() {},
            fillRect(...args) { rectangles.push(args); },
            restore() { restored = true; },
        },
        chartArea: {left: 0, top: 10, width: 120, height: 80},
        scales: {x: {getPixelForValue: value => (value - origin) / minute}},
    });
    assert.deepEqual(rectangles, [[20, 10, 100, 80]]);
    assert.equal(restored, true);
});

const windowContext = (start, end, previous = null) => ({
    start: origin + start * minute,
    end: origin + end * minute,
    previous,
});

test('staleness beyond the window shades the entire empty view using server time', () => {
    const context = windowContext(0, 180, reading(-60));
    const data = graph.updateGraphProcessData([], origin + 999 * minute, context);
    assert.equal(data.datasets[0].data.length, 0);
    assert.equal(data.datasets[1].data.length, 0);
    assert.equal(data.gaps.length, 1);
    assert.equal(data.gaps[0].start, context.start);
    assert.equal(data.gaps[0].end, context.end);
    const options = graph.updateGraphGetOptions(data);
    assert.equal(options.scales.x.min, context.start);
    assert.equal(options.scales.x.max, context.end);
    assert.equal(options.plugins.subtitle.display, true);
    assert.equal(options.scales.y.suggestedMin, undefined);
    assert.equal(options.scales.y.suggestedMax, undefined);
});

test('recovery shades the leading gap without plotting the pre-window reading', () => {
    const context = windowContext(0, 180, reading(-60));
    const data = graph.updateGraphProcessData([reading(170), reading(180)], origin, context);
    assert.equal(data.gaps.length, 1);
    assert.equal(data.gaps[0].start, context.start);
    assert.equal(data.gaps[0].end, origin + 170 * minute);
    for (const dataset of data.datasets) {
        assert.equal(dataset.data.length, 3);
        assert.equal(dataset.data[0].x, context.start);
        assert.equal(dataset.data[0].y, null);
        assert.equal(dataset.data[1].x, origin + 170 * minute);
    }
    assert.equal(graph.updateGraphGetOptions(data).scales.x.min, context.start);
});

test('pre-window freshness grace is respected on both sides of the boundary', () => {
    const context = windowContext(0, 180, reading(-10));
    const recovery = graph.updateGraphProcessData([reading(40), reading(180)], origin, context);
    assert.equal(recovery.gaps[0].start, origin + 10 * minute);
    assert.equal(recovery.gaps[0].end, origin + 40 * minute);
    const uninterrupted = graph.updateGraphProcessData([reading(0), reading(10)], origin,
        windowContext(0, 20, reading(-10)));
    assert.equal(uninterrupted.gaps.length, 0);
});

test('new history preserves window bounds without inventing leading staleness', () => {
    const context = windowContext(0, 180);
    const data = graph.updateGraphProcessData([reading(170), reading(180)], origin, context);
    assert.equal(data.gaps.length, 0);
    assert.equal(graph.updateGraphGetOptions(data).scales.x.min, context.start);
});

test('recovery exactly at window start does not label an invisible earlier gap', () => {
    const data = graph.updateGraphProcessData([reading(0), reading(10)], origin,
        windowContext(0, 10, reading(-60)));
    assert.equal(data.gaps.length, 0);
    assert.equal(data.datasets[0].data.length, 2);
    assert.equal(graph.updateGraphGetOptions(data).plugins.subtitle.display, false);
});
