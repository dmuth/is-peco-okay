# PECO Outage History

Outage readings and trends describe changes in the number of PECO customers affected by outages.

## Language

**Reading**:
A report of PECO outage counts and affected-customer counts at a particular PECO reading time.

**PECO reading time**:
The time PECO assigns to a reading, distinct from when this application collects it.
_Avoid_: Timestamp without qualification.

**Collection time**:
The time this application collects a reading, which may differ from its PECO reading time.
_Avoid_: Timestamp without qualification.

**Outage history**:
Readings within a requested time window, ordered from newest to oldest by PECO reading time.

**Trend baseline**:
The reading closest to a target time before the current reading, within the trend period's allowed tolerance.

**Trend**:
The change in affected-customer count from a trend baseline to the current reading, accompanied by a direction and status color when available.
