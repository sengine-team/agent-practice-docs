# Staleness Checker

## Agent Index
- **Kind:** spec
- **Status:** active

The staleness check reports all nodes whose `last_verified` date exceeds the
configured freshness window. Results are grouped by owner and exported as
a JSON list for downstream triage. Stale documents block the CI gate.
