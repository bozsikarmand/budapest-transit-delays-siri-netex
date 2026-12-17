# Test data

- `rt/`: BKK GTFS Realtime feeds (TripUpdates and Alerts) of 2026-12-01, reduced to four routes (tram 1, tram 47, bus 100E,
  trolleybus 78); the entity bytes are unchanged, only the stop time update lists are shortened.
- `gtfs-mini/`: the static GTFS files of the same trips.

The files in [`examples/`](../../examples/) are generated from these by `UPDATE_EXAMPLES=1 uv run pytest`.

Source: BKK open data, [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/).
