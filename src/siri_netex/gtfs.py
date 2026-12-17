"""Static GTFS: read a feed from a folder or a zip file.

Only the files and columns the converters need are read. Optional files
(calendar_dates.txt, a missing calendar.txt) and optional columns
(parent_station, direction_id, trip_headsign, ...) default to empty.
"""

from __future__ import annotations

import csv
import io
import zipfile
from collections import defaultdict
from collections.abc import Collection, Iterator
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import IO
from zoneinfo import ZoneInfo


@dataclass(frozen=True)
class Agency:
    id: str
    name: str
    url: str
    timezone: str


@dataclass(frozen=True)
class Route:
    id: str
    agency_id: str
    short_name: str
    long_name: str
    type: int
    color: str = ""


@dataclass(frozen=True)
class Stop:
    id: str
    name: str
    lat: float
    lon: float
    location_type: int = 0
    parent_station: str = ""


@dataclass(frozen=True)
class Trip:
    id: str
    route_id: str
    service_id: str
    headsign: str = ""
    direction_id: str = ""


@dataclass(frozen=True)
class StopTime:
    trip_id: str
    stop_id: str
    sequence: int
    arrival: int  # seconds after "noon minus 12 h" of the service day; may exceed 24 h
    departure: int


@dataclass(frozen=True)
class Calendar:
    service_id: str
    days: tuple[bool, ...]  # Monday .. Sunday
    start: date
    end: date


@dataclass
class Feed:
    agencies: dict[str, Agency]
    routes: dict[str, Route]
    stops: dict[str, Stop]
    trips: dict[str, Trip]
    stop_times: dict[str, list[StopTime]]  # by trip, ordered by sequence
    calendars: dict[str, Calendar] = field(default_factory=dict)
    # service_id -> {date: True (added) / False (removed)}
    exceptions: dict[str, dict[date, bool]] = field(default_factory=dict)

    @property
    def timezone(self) -> ZoneInfo:
        return ZoneInfo(next(iter(self.agencies.values())).timezone)


def parse_time(value: str) -> int:
    """'25:10:00' -> seconds. GTFS times may pass 24:00 for trips after midnight."""
    h, m, s = (int(x) for x in value.strip().split(":"))
    return h * 3600 + m * 60 + s


def parse_date(value: str) -> date:
    return datetime.strptime(value.strip(), "%Y%m%d").date()


def service_time(day: date, seconds: int, tz: ZoneInfo) -> datetime:
    """Wall-clock time of a GTFS time on a service day.

    GTFS measures times from "noon minus 12 h", which differs from midnight
    on the days the clocks change.
    """
    noon = datetime(day.year, day.month, day.day, 12, tzinfo=tz)
    return (noon - timedelta(hours=12)) + timedelta(seconds=seconds)


class _Source:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.zip = zipfile.ZipFile(path) if path.is_file() else None

    def rows(self, name: str, required: bool = True) -> Iterator[dict[str, str]]:
        """Rows of one file, read as a stream (stop_times.txt of a city can be gigabytes)."""
        if self.zip is not None:
            if name not in self.zip.namelist():
                if required:
                    raise FileNotFoundError(f"{self.path}: {name} missing")
                return
            stream: IO[str] = io.TextIOWrapper(self.zip.open(name), encoding="utf-8-sig", newline="")
        else:
            file = self.path / name
            if not file.exists():
                if required:
                    raise FileNotFoundError(f"{file} missing")
                return
            stream = file.open(encoding="utf-8-sig", newline="")
        with stream:
            for row in csv.DictReader(stream):
                yield {k.strip(): (v or "").strip() for k, v in row.items() if k is not None}


def load(
    path: str | Path,
    routes: Collection[str] | None = None,
    trips: Collection[str] | None = None,
) -> Feed:
    """Read a feed; `routes` (ids or short names) and `trips` keep only those trips."""
    src = _Source(Path(path))
    agencies = {
        r.get("agency_id", ""): Agency(
            r.get("agency_id", ""),
            r["agency_name"],
            r["agency_url"],
            r["agency_timezone"],
        )
        for r in src.rows("agency.txt")
    }
    default_agency = next(iter(agencies))
    all_routes = {
        r["route_id"]: Route(
            r["route_id"],
            r.get("agency_id") or default_agency,
            r.get("route_short_name", ""),
            r.get("route_long_name", ""),
            int(r["route_type"]),
            r.get("route_color", ""),
        )
        for r in src.rows("routes.txt")
    }
    if routes is not None:
        wanted = set(routes)
        all_routes = {k: v for k, v in all_routes.items() if k in wanted or v.short_name in wanted}
    stops = {
        r["stop_id"]: Stop(
            r["stop_id"],
            r.get("stop_name", ""),
            float(r.get("stop_lat") or 0),
            float(r.get("stop_lon") or 0),
            int(r.get("location_type") or 0),
            r.get("parent_station", ""),
        )
        for r in src.rows("stops.txt")
    }
    keep_trips = set(trips) if trips is not None else None
    trip_map = {
        r["trip_id"]: Trip(
            r["trip_id"],
            r["route_id"],
            r["service_id"],
            r.get("trip_headsign", ""),
            r.get("direction_id", ""),
        )
        for r in src.rows("trips.txt")
        if r["route_id"] in all_routes and (keep_trips is None or r["trip_id"] in keep_trips)
    }
    stop_times: dict[str, list[StopTime]] = defaultdict(list)
    for r in src.rows("stop_times.txt") if trip_map else ():
        if r["trip_id"] not in trip_map:
            continue
        arr = r.get("arrival_time") or r.get("departure_time", "")
        dep = r.get("departure_time") or arr
        if not arr:
            continue  # untimed stop: interpolation is out of scope
        stop_times[r["trip_id"]].append(
            StopTime(
                r["trip_id"],
                r["stop_id"],
                int(r["stop_sequence"]),
                parse_time(arr),
                parse_time(dep),
            )
        )
    for times in stop_times.values():
        times.sort(key=lambda st: st.sequence)
    services = {t.service_id for t in trip_map.values()}
    names = (
        "monday",
        "tuesday",
        "wednesday",
        "thursday",
        "friday",
        "saturday",
        "sunday",
    )
    calendars = {
        r["service_id"]: Calendar(
            r["service_id"],
            tuple(r[d] == "1" for d in names),
            parse_date(r["start_date"]),
            parse_date(r["end_date"]),
        )
        for r in src.rows("calendar.txt", required=False)
        if r["service_id"] in services
    }
    exceptions: dict[str, dict[date, bool]] = defaultdict(dict)
    for r in src.rows("calendar_dates.txt", required=False):
        if r["service_id"] in services:
            exceptions[r["service_id"]][parse_date(r["date"])] = r["exception_type"] == "1"
    return Feed(
        agencies,
        all_routes,
        stops,
        trip_map,
        dict(stop_times),
        calendars,
        dict(exceptions),
    )
