from __future__ import annotations

import os
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from google.transit import gtfs_realtime_pb2 as rt
from lxml import etree

from siri_netex import gtfs, netex, siri, validate
from siri_netex.cli import main

DATA = Path(__file__).parent / "data"
EXAMPLES = Path(__file__).parents[1] / "examples"
BUD = ZoneInfo("Europe/Budapest")
NOW = datetime(2026, 12, 1, 10, 30, tzinfo=BUD)
S = "{http://www.siri.org.uk/siri}"
N = "{http://www.netex.org.uk/netex}"


def _schemas_present() -> bool:
    return all((validate.ROOT / p).exists() for p in validate.ENTRY.values())


needs_schemas = pytest.mark.skipif(
    not _schemas_present() and not os.environ.get("CI"),
    reason="run scripts/fetch-schemas.sh to validate against the XSDs",
)


@pytest.fixture(scope="module")
def feed() -> gtfs.Feed:
    return gtfs.load(DATA / "gtfs-mini")


def _rt(name: str) -> rt.FeedMessage:
    return siri.load_feed((DATA / "rt" / f"{name}.pb").read_bytes())


# ------------------------------------------------------------------ GTFS


def test_times_after_midnight() -> None:
    assert gtfs.parse_time("25:10:05") == 25 * 3600 + 10 * 60 + 5
    assert netex._clock(gtfs.parse_time("25:10:05")) == ("01:10:05", 1)


def test_service_time_counts_from_noon_minus_twelve_hours() -> None:
    # Clocks go forward on 29 March 2026: 08:00 is still 08:00 local time.
    t = gtfs.service_time(date(2026, 3, 29), 8 * 3600, BUD)
    assert (t.astimezone(BUD).hour, t.astimezone(BUD).minute) == (8, 0)


def test_filters(feed: gtfs.Feed) -> None:
    by_name = gtfs.load(DATA / "gtfs-mini", routes=["47"])
    assert {t.route_id for t in by_name.trips.values()} == {"3470"}
    by_trip = gtfs.load(DATA / "gtfs-mini", trips={"D26927125"})
    assert list(by_trip.stop_times) == ["D26927125"]
    assert len(feed.trips) == 20


# ------------------------------------------------------------------ SIRI ET


def test_et_takes_expected_times_from_the_feed(feed: gtfs.Feed) -> None:
    root, report = siri.estimated_timetable(feed, _rt("trip_updates"), now=NOW)
    assert report.unknown_trips == [] and report.unmatched_calls == 0
    journeys = root.findall(f".//{S}EstimatedVehicleJourney")
    assert len(journeys) == 20
    # The fixture keeps a few stop time updates per trip: each one gives its call an expected time,
    # the other calls keep only their aimed times.
    updates = sum(len(e.trip_update.stop_time_update) for e in _rt("trip_updates").entity)
    calls = root.findall(f".//{S}EstimatedCall")
    with_expected = [
        c
        for c in calls
        if c.find(f"{S}ExpectedArrivalTime") is not None or c.find(f"{S}ExpectedDepartureTime") is not None
    ]
    assert len(with_expected) == updates == 109
    assert len(calls) > updates


def test_et_uses_delay_when_the_feed_has_no_time(feed: gtfs.Feed) -> None:
    msg = rt.FeedMessage()
    msg.header.gtfs_realtime_version = "2.0"
    msg.header.timestamp = int(NOW.timestamp())
    tu = msg.entity.add(id="1").trip_update
    tu.trip.trip_id = "D26927125"
    tu.trip.start_date = "20261201"
    first = feed.stop_times["D26927125"][1]
    u = tu.stop_time_update.add(stop_sequence=first.sequence)
    u.arrival.delay = 120
    root, _ = siri.estimated_timetable(feed, msg)
    call = root.findall(f".//{S}EstimatedCall")[1]
    aimed = datetime.fromisoformat(call.findtext(f"{S}AimedArrivalTime", ""))
    expected = datetime.fromisoformat(call.findtext(f"{S}ExpectedArrivalTime", ""))
    assert (expected - aimed).total_seconds() == 120


def test_et_reports_unknown_trips(feed: gtfs.Feed) -> None:
    msg = rt.FeedMessage()
    msg.header.gtfs_realtime_version = "2.0"
    msg.entity.add(id="x").trip_update.trip.trip_id = "NOPE"
    _, report = siri.estimated_timetable(feed, msg, now=NOW)
    assert report.unknown_trips == ["NOPE"]


# ------------------------------------------------------------------ SIRI SX


def test_plain_text() -> None:
    assert siri.plain_text("<p><strong>A</strong> &amp; B</p>\n<p>C</p>") == "A & B\nC"


def test_sx_maps_cause_effect_and_references(feed: gtfs.Feed) -> None:
    root, report = siri.situation_exchange(_rt("alerts"), feed, now=NOW)
    situations = root.findall(f".//{S}PtSituationElement")
    assert [s.findtext(f"{S}SituationNumber") for s in situations] == [
        "bkkinfo-153774",
        "bkkinfo-154230",
        "bkkinfo-153650",
    ]
    closure = situations[2]
    assert closure.findtext(f"{S}AlertCause") == "demonstration"  # GTFS cause 5, as BKK sent it
    assert closure.findtext(f".//{S}Condition") == "noService"
    assert "<" not in "".join(closure.itertext())
    stops = closure.findall(f".//{S}AffectedLine/{S}StopPoints/{S}AffectedStopPoint")
    assert len(stops) >= 6
    # The Christmas tram (F3470) is not in the reduced static feed.
    assert "F3470" in report.unknown_routes


# ------------------------------------------------------------------ NeTEx


def test_transport_modes() -> None:
    assert [netex.transport_mode(t) for t in (0, 3, 11, 109, 700, 900, 1000, 42)] == [
        "tram",
        "bus",
        "trolleyBus",
        "rail",
        "bus",
        "tram",
        "water",
        "other",
    ]


def test_netex_structure(feed: gtfs.Feed) -> None:
    root = netex.publication_delivery(feed, now=NOW)
    count = {tag: len(root.findall(f".//{N}{tag}")) for tag in ("Line", "ServiceJourney", "Quay", "DayType")}
    assert count == {"Line": 4, "ServiceJourney": 20, "Quay": 112, "DayType": 1}
    assert root.find(f".//{N}DaysOfWeek").text == "Monday Tuesday Wednesday Thursday Friday Saturday Sunday"


def test_netex_parent_stations_and_exceptions() -> None:
    feed = gtfs.load(DATA / "gtfs-mini")
    parent = gtfs.Stop("ST1", "Station", 47.5, 19.05, location_type=1)
    first = feed.stop_times["D26927125"][0].stop_id
    child = feed.stops[first]
    feed.stops["ST1"] = parent
    feed.stops[first] = gtfs.Stop(child.id, child.name, child.lat, child.lon, 0, "ST1")
    feed.exceptions["DEMO"] = {date(2026, 12, 24): False}
    root = netex.publication_delivery(feed, now=NOW)
    station = root.find(f".//{N}StopPlace[@id='BKK:StopPlace:ST1']")
    assert station is not None
    assert [q.get("id") for q in station.iter(f"{N}Quay")] == [f"BKK:Quay:{first}"]
    removed = root.find(f".//{N}DayTypeAssignment[{N}Date='2026-12-24']")
    assert removed is not None and removed.findtext(f"{N}isAvailable") == "false"


# ------------------------------------------------------------------ schemas and examples


@needs_schemas
def test_outputs_are_schema_valid(feed: gtfs.Feed) -> None:
    et, _ = siri.estimated_timetable(feed, _rt("trip_updates"), now=NOW)
    sx, _ = siri.situation_exchange(_rt("alerts"), feed, now=NOW)
    nx = netex.publication_delivery(feed, now=NOW)
    for doc in (et, sx, nx):
        assert validate.errors(doc) == []


@needs_schemas
def test_optional_fields_stay_valid() -> None:
    """Fields the reduced fixture lacks (headsign, direction) but full feeds have."""
    feed = gtfs.load(DATA / "gtfs-mini")
    for tid, t in list(feed.trips.items()):
        feed.trips[tid] = gtfs.Trip(t.id, t.route_id, t.service_id, "Városház tér", "1")
    et, _ = siri.estimated_timetable(feed, _rt("trip_updates"), now=NOW)
    assert et.findtext(f".//{S}DestinationName") == "Városház tér"
    assert et.findtext(f".//{S}DirectionRef") == "1"
    nx = netex.publication_delivery(feed, now=NOW)
    assert nx.findtext(f".//{N}DirectionType") == "inbound"
    assert nx.findtext(f".//{N}ServiceJourney/{N}Name") == "Városház tér"
    for doc in (et, nx):
        assert validate.errors(doc) == []


@needs_schemas
def test_validator_catches_a_dangling_reference(feed: gtfs.Feed) -> None:
    nx = netex.publication_delivery(feed, now=NOW)
    nx.find(f".//{N}DayTypeRef").set("ref", "BKK:DayType:NOPE")
    assert any("keyref" in e for e in validate.errors(nx))


def _examples(feed: gtfs.Feed) -> dict[str, bytes]:
    et, _ = siri.estimated_timetable(feed, _rt("trip_updates"), now=NOW)
    sx, _ = siri.situation_exchange(_rt("alerts"), feed, now=NOW)
    nx = netex.publication_delivery(feed, now=NOW)
    return {
        "siri-et.xml": siri.to_bytes(et),
        "siri-sx.xml": siri.to_bytes(sx),
        "netex.xml": netex.to_bytes(nx),
    }


def test_examples_are_current(feed: gtfs.Feed) -> None:
    """examples/ is generated from tests/data; regenerate with UPDATE_EXAMPLES=1."""
    for name, data in _examples(feed).items():
        path = EXAMPLES / name
        if os.environ.get("UPDATE_EXAMPLES"):
            path.parent.mkdir(exist_ok=True)
            path.write_bytes(data)
        assert path.read_bytes() == data, f"{name} is out of date"


def test_cli(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    out = tmp_path / "sx.xml"
    assert (
        main(
            [
                "sx",
                str(DATA / "rt" / "alerts.pb"),
                "--gtfs",
                str(DATA / "gtfs-mini"),
                "-o",
                str(out),
            ]
        )
        == 0
    )
    assert etree.parse(str(out)).getroot().tag == f"{S}Siri"
    assert "routes not in the static feed: 3490, F3470" in capsys.readouterr().err
    assert (
        main(
            [
                "netex",
                str(DATA / "gtfs-mini"),
                "--routes",
                "nope",
                "-o",
                str(tmp_path / "n.xml"),
            ]
        )
        == 1
    )
