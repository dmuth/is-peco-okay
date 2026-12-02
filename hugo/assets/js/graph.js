

/**
* Format our date and time for the graph.
*/
function formatDateTimeGraph(datetime) {

    var datetime = new Date(datetime);
    var retval = new Intl.DateTimeFormat('en-US', {
        month: "short",
        day: "numeric",
        hour: "numeric",
        minute: "numeric",
        }).format(datetime);

    return(retval);

} // End of formatDateTimeGraph()


/**
* Turn our data into a data structure for our graph.
*/
function updateGraphProcessData(data_in, now = Date.now(), windowContext = null) {

    var pointRadius = data_in.length > 300 ? 0 : 3;
    var data = {
        gaps: [],
        window: windowContext,
        datasets: [
            {
            label: "Customers Impacted",
            data: [],
            borderColor: "blue",
            borderWidth: 3,
            spanGaps: false,
            pointStyle: "circle",
            pointRadius: pointRadius,
            pointHoverRadius: 3,
            pointBorderColor: "blue",
            pointBackgroundColor: "blue",
            yAxisID: 'y',
            },
            {
            label: "Outages",
            data: [],
            borderColor: "red",
            borderWidth: 3,
            spanGaps: false,
            pointStyle: "circle",
            pointRadius: pointRadius,
            pointHoverRadius: 3,
            pointBorderColor: "red",
            pointBackgroundColor: "red",
            yAxisID: 'y2',
            },
            ],
        }

    const staleAfter = 20 * 60 * 1000;
    const end = windowContext ? windowContext.end : now;
    let previous = windowContext && windowContext.previous
        ? new Date(windowContext.previous.PecoDateTime).getTime() : undefined;

    data_in.forEach(value => {
        const timestamp = new Date(value.PecoDateTime).getTime();
        if (previous !== undefined && timestamp - previous > staleAfter) {
            const start = Math.max(previous + staleAfter,
                windowContext ? windowContext.start : previous + staleAfter);
            if (start < timestamp) {
                data.gaps.push({start: start, end: timestamp});
                // Render-only missing points break both lines; nothing is persisted.
                data.datasets.forEach(dataset => dataset.data.push({x: start, y: null}));
            }
        }
        data.datasets[0].data.push({x: timestamp, y: value.customers_outages});
        data.datasets[1].data.push({x: timestamp, y: value.outages});
        previous = timestamp;
    });

    if (previous !== undefined && end - previous > staleAfter) {
        data.gaps.push({
            start: Math.max(previous + staleAfter,
                windowContext ? windowContext.start : previous + staleAfter),
            end: end,
        });
    }

    return(data);

} // End of updateGraphProcessData()


/**
* Get our options for the graph.
*/
function updateGraphGetOptions(data) {

    var options = {
        scales: {
            y: {
                title: {
                    display: true,
                    text: "Customers Impacted"
                    },
                    ticks: {
                        // Don't show decimal points if we have a very small range.
                        precision: 0
                    },
                    position: "left",
                },
            y2: {
                title: {
                    display: true,
                    text: "Outages"
                    },
                    ticks: {
                        // Don't show decimal points if we have a very small range.
                        precision: 0
                    },
                    position: "right",
                },
            x: {
                // Millisecond coordinates preserve elapsed time without a date adapter.
                type: "linear",
                ticks: {
                    callback: value => formatDateTimeGraph(value),
                    maxTicksLimit: 24
                    },
                },
            },
        plugins: {
            tooltip: {
                callbacks: {
                    title: items => items.length ? formatDateTimeGraph(items[0].parsed.x) : "",
                },
            },
            subtitle: {
                display: data.gaps.length > 0,
                text: "Shaded areas: No fresh data (over 20 minutes without an update)",
                padding: 10,
            },
            legend: {
                display: true,
                position: "bottom",
                }
            }
        }

    //
    // If we have a relatively flat line and therefore a low difference between 
    // min and max values, add in some suggested minimums and maximums so there
    // are more than 1 or 2 tickmarks on the y-axis.
    //
    const values = data.datasets[0].data.filter(point => point.y !== null).map(point => point.y);
    var min = Math.min(...values);
    var max = Math.max(...values);
    const points = data.datasets[0].data;
    if (data.window) {
        options.scales.x.min = data.window.start;
        options.scales.x.max = data.window.end;
    } else if (points.length) {
        options.scales.x.min = points[0].x;
        options.scales.x.max = Math.max(points[points.length - 1].x,
            ...data.gaps.map(gap => gap.end));
    }
    var diff = max - min;
    var min_diff = 10;

    if (values.length && diff < min_diff) {

        var suggestedMin = min - 5;
        if (suggestedMin < 0) {
            suggestedMin = 0;
        }

        options.scales.y.suggestedMin = suggestedMin;
        options.scales.y.suggestedMax = max + 5;

    }

    return(options);

} // End of updateGraphGetOptions()


/**
* Shade missing-data intervals behind the outage lines.
*/
function graphGapPlugin(data) {

    return {
        id: "outage-data-gaps",
        beforeDraw(chart) {
            const {ctx, chartArea, scales} = chart;
            if (!chartArea) {
                return;
            }
            ctx.save();
            ctx.beginPath();
            ctx.rect(chartArea.left, chartArea.top, chartArea.width, chartArea.height);
            ctx.clip();
            ctx.fillStyle = "rgba(120, 120, 120, 0.18)";
            data.gaps.forEach(gap => {
                const left = scales.x.getPixelForValue(gap.start);
                const right = scales.x.getPixelForValue(gap.end);
                ctx.fillRect(left, chartArea.top, right - left, chartArea.height);
            });
            ctx.restore();
        },
    };

} // End of graphGapPlugin()


/**
* Size the desktop graph to leave room for the content beneath it.
*/
function updateGraphHeight() {

    var container = document.getElementById("peco-status-recent-graph-container");

    if (window.innerWidth <= 1024) {
        container.style.height = "";
        return;
    }

    var graphRect = container.getBoundingClientRect();
    var contentBelowGraph = document.body.scrollHeight - window.scrollY - graphRect.bottom;
    var availableHeight = window.innerHeight - graphRect.top - contentBelowGraph - 16;

    container.style.height = `${Math.max(320, Math.floor(availableHeight))}px`;

} // End of updateGraphHeight()


/**
* Return a callback that will update our graph.
*/
function updateGraphCallbackFactory(data, options) {

    return(function() {

    updateGraphHeight();
    options.maintainAspectRatio = window.innerWidth <= 1024;

    //
    // We're saving the chart as a global, as we'll need to call destroy() on it
    // whenever we resize the window.
    //
    var canvas = document.getElementById("peco-status-recent-graph").getContext("2d");
    window.chart = new Chart(canvas, {
        type: "line",
        data: data,
        options: options,
        plugins: [graphGapPlugin(data)],
        });

    var element = document.getElementById("peco-status-recent");
    document.getElementById("peco-status-recent-loading").classList.add("display-none");
    fadeIn(element, .05, 50);

    });

} // End of updateGraphCallbackFactory()


/**
* Return a callback that is fired whenever the screen is resized.
*/
function handleResizeCallbackFactory(updateGraphCallback) {

    return(function() {

    var date = new Date();
    console.log(`${formatDate(date)} ${formatTime(date)}: Window resized, regenerating graph...`);
    window.chart.destroy();
    updateGraphCallback();

    });

} // End of handleResizeCallbackFactory()


/**
* Update our graph.
*/
function updateGraph(data_in, windowContext = null) {

    var data = updateGraphProcessData(data_in, Date.now(), windowContext);
    //console.log("DATA", JSON.stringify(data, null, 2)); // Debugging

    var options = updateGraphGetOptions(data);

    //
    // Get a closure to update our graph, call it, then pass the closure
    // into our handler for screen resizing.
    //
    updateGraphCallback = updateGraphCallbackFactory(data, options);
    updateGraphCallback();

    handleResizeCallback = handleResizeCallbackFactory(updateGraphCallback);
    window.addEventListener('resize', handleResizeCallback);

} // End of updateGraph()
