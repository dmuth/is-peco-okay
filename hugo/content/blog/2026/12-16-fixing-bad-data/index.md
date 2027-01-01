---
title: "Fixing Bad Data from PECO"
date: 2026-12-16T06:07:00
author: "[Douglas Muth](https://www.dmuth.org/contact)"
---

Now that the website has views that show outage data over longer periods, I see that we get bad data from PECO time to time.

I'm fairly certain that we didn't have multiple outages of 500,000 customers in a single evening.  However, I could be wrong.  So rather than just deleting the data, I introduced an `is_bad` field to the database which lets me mark readings that should be ignored because they are suspected to be bad/corrupt.  That preserves the reading in case I happen to be wrong, but lets me filter it out from public views in the meantime.

Before:

[![Bad Outage Data from PECO](bad-outage-data-from-peco.png)](/blog/2026/12-16-fixing-bad-data/bad-outage-data-from-peco.png)

And after:

[![Fixed Data](fixed-data.png)](/blog/2026/12-16-fixing-bad-data/fixed-data.png)
