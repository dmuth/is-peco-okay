---
title: "Stale Data on PECO's Outage Tracker"
date: 2026-12-01T21:07:00
author: "[Douglas Muth](https://www.dmuth.org/contact)"
---

While working on the site earlier tonight (ironically, while rolling out this blog feature), I noticed something weird--outage data didn't seem to be updating.

I did some troubleshooting on my end and realized it wasn't my setup when I saw that [even PECO's status page](https://www.peco.com/outages/experiencing-an-outage/outage-map) had stale data on it.

While this was happening, I added a feature to the Javascript that powers the graph--if there is a gap of more than 20 minutes in the data, the area is shaded and a note is printed.  The end result is that we get clarity when PECO's outage data is stale:

[![Stale Data the Outage Tracker](stale-data-on-the-outage-tracker.png)](/blog/2026/stale-data-on-the-outage-tracker/stale-data-on-the-outage-tracker.png)
