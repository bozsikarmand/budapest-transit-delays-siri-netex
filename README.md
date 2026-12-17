# budapest-transit-delays-siri-netex

[Magyar változat](README.hu.md)

Converts GTFS and GTFS Realtime to the European public transport standards:

| Input | Output | Command |
|---|---|---|
| static GTFS | NeTEx `PublicationDelivery`: operators, stop places, lines, journey patterns, calendar, timetable | `siri-netex netex` |
| GTFS Realtime TripUpdates | SIRI Estimated Timetable (ET) | `siri-netex et` |
| GTFS Realtime Alerts | SIRI Situation Exchange (SX) | `siri-netex sx` |

Every output is validated against the official XSDs (SIRI 2.2.1, NeTEx 1.3.2), including NeTEx's key and key-reference constraints. The test data and the examples are Budapest feeds (BKK), and the tool was run on the full BKK feeds as well (see [Run on the full BKK feeds](#run-on-the-full-bkk-feeds)).

It is part of the Budapest Transit Delays project, which collects the BKK realtime feeds and measures delays.

## Why

The EU's MMTIS regulation (2017/1926, as amended by 2024/490) names NeTEx for timetable data and SIRI for realtime data published on the national access points. Another format is accepted if it can be proven fully compatible and interoperable with them, for example through automatic converters and validators. Many operators publish GTFS and GTFS Realtime instead. This tool shows the mapping between the two worlds on real data, with every decision written down and every output checked against the schemas.

## Example

```bash
uv sync
scripts/fetch-schemas.sh            # official XSDs into schemas/ (not committed)

uv run siri-netex netex tests/data/gtfs-mini -o netex.xml --validate
uv run siri-netex et tests/data/gtfs-mini tests/data/rt/trip_updates.pb -o et.xml --validate
uv run siri-netex sx tests/data/rt/alerts.pb --gtfs tests/data/gtfs-mini -o sx.xml --validate
uv run siri-netex validate netex.xml et.xml sx.xml
```

Generated files: [NeTEx](examples/netex.xml), [SIRI ET](examples/siri-et.xml), [SIRI SX](examples/siri-sx.xml).

A SIRI SX situation from the test data, an alert about tram 47 and 49:

```xml
<PtSituationElement>
  <CreationTime>2026-12-01T10:30:00+01:00</CreationTime>
  <ParticipantRef>BKK</ParticipantRef>
  <SituationNumber>bkkinfo-153650</SituationNumber>
  <Source><SourceType>feed</SourceType></Source>
  <Progress>open</Progress>
  <ValidityPeriod>
    <StartTime>2026-12-06T11:40:00+01:00</StartTime>
    <EndTime>2026-12-06T14:20:00+01:00</EndTime>
  </ValidityPeriod>
  <AlertCause>demonstration</AlertCause>
  <Summary xml:lang="en">does not operate between Szent Gellért tér - Műegyetem M and Deák Ferenc tér M</Summary>
  <Summary xml:lang="hu">nem közlekedik a Szent Gellért tér - Műegyetem M és a Deák Ferenc tér M között</Summary>
  ...
  <Affects><Networks><AffectedNetwork>
    <AffectedLine>
      <LineRef>3470</LineRef>
      <StopPoints>
        <AffectedStopPoint><StopPointRef>F01006</StopPointRef><StopPointName>Kálvin tér M</StopPointName></AffectedStopPoint>
        ...
  <Consequences><Consequence><Condition>noService</Condition></Consequence></Consequences>
</PtSituationElement>
```

Feeds can also be read from a URL, for example `siri-netex et budapest_gtfs.zip "https://go.bkk.hu/api/query/v1/ws/gtfs-rt/full/TripUpdates.pb?key=$BKK_API_KEY"`.

## Mapping

### NeTEx (static GTFS)

One `CompositeFrame` with five frames:

| GTFS | NeTEx | Notes |
|---|---|---|
| `agency.txt` | `ResourceFrame` / `Operator` | |
| `stops.txt` | `SiteFrame` / `StopPlace` + `Quay` | A stop with a `parent_station` becomes a `Quay` of the parent's `StopPlace`. A stop without one becomes a `StopPlace` with a single `Quay`: grouping the two sides of a street by name or distance would be a guess. The mode and `StopPlaceType` come from the routes that call at the stop. |
| `routes.txt` | `ServiceFrame` / `Line` | `route_type` (basic and extended) → `TransportMode`; `route_color` → `Presentation/Colour`. |
| stops of trips | `ScheduledStopPoint` + `PassengerStopAssignment` | One point per stop that a trip calls at, assigned to its `Quay`. |
| distinct stop sequences | `ServiceJourneyPattern` | One pattern per line, direction and stop sequence. |
| `calendar.txt` | `ServiceCalendarFrame` / `DayType` + `OperatingPeriod` | Days of week → `PropertyOfDay/DaysOfWeek`. |
| `calendar_dates.txt` | dated `DayTypeAssignment` | `isAvailable` is `false` for removed days. |
| `trips.txt` + `stop_times.txt` | `TimetableFrame` / `ServiceJourney` + `TimetabledPassingTime` | Times past 24:00 become a time of day and a `DayOffset`. The first stop has no arrival time, the last no departure time. |

All ids have the form `BKK:<Type>:<GTFS id>`; the prefix is set with `--codespace`.

### SIRI ET (TripUpdates)

Each TripUpdate becomes an `EstimatedVehicleJourney` that lists every stop of the trip:

- **Aimed times** come from the static timetable, on the trip's `start_date`. GTFS counts times from "noon minus 12 hours", which is not midnight on the days the clocks change; the conversion follows the specification.
- **Expected times** come from the update's `time`. BKK leaves `delay` empty and sends absolute times; when a feed sends only `delay`, the expected time is aimed time + delay.
- Updates are matched to stops by `stop_sequence`, then by `stop_id`. A stop without an update keeps only its aimed times.
- A cancelled trip or a skipped stop gets `Cancellation`.
- `DirectionRef` is `direction_id`, or `0` when the feed has none (the element is mandatory).

### SIRI SX (Alerts)

Each Alert becomes a `PtSituationElement`:

| GTFS Realtime | SIRI | Notes |
|---|---|---|
| entity id | `SituationNumber` | |
| `active_period` | `ValidityPeriod` | `Progress` is `closed` when every period has ended. |
| `cause` | `AlertCause` | e.g. `CONSTRUCTION` → `constructionWork`, `STRIKE` → `industrialAction`. |
| `effect` | `Consequence/Condition` | e.g. `NO_SERVICE` → `noService`, `DETOUR` → `diverted`. SIRI has no condition for `ACCESSIBILITY_ISSUE`; it becomes `undefinedStatus` and the text says what is wrong. |
| `header_text`, `description_text` | `Summary`, `Description` | One element per language (`xml:lang`). BKK's descriptions are HTML; SIRI text has no markup, so they are reduced to plain text, one line per paragraph. |
| `url` | `InfoLinks` | |
| `informed_entity` | `Affects` | Route + stop → `AffectedLine/StopPoints`; stop only → `StopPoints`; agency only → `Operators`. |

The conversion writes the references as they are. With `--gtfs` it reports the routes and stops that the static feed does not know, instead of dropping them.

## Run on the full BKK feeds

The full BKK static GTFS of 2026-12-16 (73 MB zip, 543 MB `stop_times.txt`) and the realtime feeds of 2026-12-01:

| Command | Result | Time | Memory |
|---|---|---|---|
| `netex --routes 47` | 1 line, valid | 22 s | 168 MB |
| `netex --routes 47,100E,78,1 --validate` | 4 lines, 136 stop places, 21 journey patterns, 42 day types, 12,050 journeys, 214,946 passing times (2,522 arrivals after midnight, with a day offset); 83 MB, valid | 132 s | 843 MB |
| `et --validate` | 4,280 journeys, valid; 962 trips of the older realtime feed are not in the newer timetable and are reported | 24 s | 389 MB |
| `sx --gtfs --validate` | valid; 16 routes and 7 stops reported as unknown to the newer timetable | 1 s | 51 MB |

The loader streams the files and keeps only the selected trips, so a single line does not need the whole timetable in memory. The full network in one NeTEx file is out of scope: the tree would not fit in memory.

The full feed exposed one bug that the reduced test data could not show: trips with a headsign produced an element in the wrong place. It is fixed, and a test now covers the fields the reduced data lacks.

## Limitations

- **One file, all frames.** There is no split into a common file and per-line files, as some national profiles (e.g. Nordic, EPIP) require. The output is valid against the base NeTEx schema, not checked against a profile.
- **No shapes, fares, transfers or pathways.** `shapes.txt`, fares, `transfers.txt` and `pathways.txt` are not converted.
- **Untimed stops** (empty `arrival_time` and `departure_time`) are skipped, not interpolated.
- **SIRI as documents, not a service.** The output is a `ServiceDelivery` file. There is no request/response or subscription server.
- **No VehiclePositions → SIRI VM.** Not implemented.

## Development

```bash
uv sync
scripts/fetch-schemas.sh
uv run ruff check . && uv run ruff format --check . && uv run mypy && uv run pytest
UPDATE_EXAMPLES=1 uv run pytest     # regenerate examples/ after a change in the output
```

The schema tests are skipped locally when `schemas/` is missing, and fail in CI. Loading the NeTEx schema takes about 15 seconds.

## Licence

MIT, see [LICENSE](LICENSE). The test data and the examples are derived from BKK open data, [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). The SIRI and NeTEx schemas are not included; `scripts/fetch-schemas.sh` downloads them from [TransmodelEcosystem](https://github.com/TransmodelEcosystem).
