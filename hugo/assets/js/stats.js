/** Render the fixed-window summary once; timestamps are Unix milliseconds. */
function renderStats(data) {
    const date = value => value === null ? "Unavailable" : new Date(value).toLocaleString("en-US", {
        month: "short", day: "numeric", year: "numeric",
        hour: "numeric", minute: "2-digit", second: "2-digit", timeZoneName: "short",
    });
    const number = (value, decimals = 0) => value === null ? "Unavailable" : value.toLocaleString(undefined, {
        minimumFractionDigits: decimals, maximumFractionDigits: decimals,
    });
    const set = (key, value) => { document.getElementById(`stats-${key}`).textContent = value; };

    for (const metric of ["mean", "p5", "median", "p95", "min", "max"]) {
        set(`customers_impacted-${metric}`, number(data.customers_impacted[metric], ["min", "max", "median", "p5", "p95"].includes(metric) ? 0 : 2));
    }
    for (const metric of ["min", "max"]) {
        set(`customers_impacted-${metric}_timestamp`, date(data.customers_impacted[`${metric}_timestamp`]));
    }
    set("sample_count", number(data.sample_count));
    for (const key of ["earliest_reading", "latest_reading", "generated_at"]) {
        set(key, date(data[key]));
    }
    document.getElementById("peco-stats-empty").hidden = data.sample_count !== 0;
    document.getElementById("peco-stats-content").hidden = false;
}

async function fetchStats() {
    try {
        const response = await fetch("/api/stats", {signal: AbortSignal.timeout(5000)});
        if (!response.ok) {
            throw new Error(`Statistics request failed: ${response.status}`);
        }
        renderStats(await response.json());
    } catch (error) {
        document.getElementById("peco-stats-content").hidden = true;
        document.getElementById("peco-stats-error").hidden = false;
        console.error(error);
    } finally {
        document.getElementById("peco-stats-loading").hidden = true;
    }
}

fetchStats();
