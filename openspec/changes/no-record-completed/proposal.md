# "They hold nothing" counts as Completed

## Why

A broker that answers that it holds no data on the person showed under Monitoring and was asked again every cycle, so
the Overview showed nothing completed even after such answers. The person reads "we hold nothing about you" as the end
of that request.

## What Changes

- A `no_record` request is in the Completed bucket, with "they hold nothing" beside it, whether the cycle is on or off.
- It has no next request date, and the core does not write a new letter to that broker after the interval.
- "they say deleted" is unchanged: Monitoring with the cycle on, Completed with it off.
- Monthly reports count only "they say deleted" as moved to Monitoring.

## Capabilities

### Modified Capabilities

- `removal-monitoring`: the re-request cycle and the status buckets.

## Impact

- `brokerbane/monitoring.py`, `brokerbane/core/tracker.py`, `brokerbane/reports.py`, `web/assets/js/screens/overview.js`.
- Tests in `tests/test_monitoring.py`.
