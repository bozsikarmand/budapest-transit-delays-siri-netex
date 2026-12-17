"""GTFS Realtime -> SIRI 2.2: Estimated Timetable (ET) and Situation Exchange (SX).

ET: each TripUpdate becomes an EstimatedVehicleJourney. The aimed times come
from the static timetable, the expected times from the feed. BKK leaves the
`delay` field empty and sends absolute times, so expected times are taken from
`time` when present and from aimed + `delay` otherwise.

SX: each Alert becomes a PtSituationElement. GTFS causes map to AlertCause,
effects to a Consequence's Condition. The HTML of BKK's descriptions is
reduced to plain text, as SIRI text elements carry no markup.
"""

from __future__ import annotations

import html
import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from google.transit import gtfs_realtime_pb2 as rt
from lxml import etree

from .gtfs import Feed, StopTime, parse_date, service_time

NS = "http://www.siri.org.uk/siri"
VERSION = "2.2"


def _el(tag: str, text: object = None, **attrs: str) -> etree._Element:
    e = etree.Element(f"{{{NS}}}{tag}", nsmap={None: NS}, **attrs)
    if text is not None:
        e.text = str(text)
    return e


def _sub(parent: etree._Element, tag: str, text: object = None, **attrs: str) -> etree._Element:
    e = etree.SubElement(parent, f"{{{NS}}}{tag}", **attrs)
    if text is not None:
        e.text = str(text)
    return e


def iso(t: datetime) -> str:
    return t.isoformat(timespec="seconds")


def load_feed(data: bytes) -> rt.FeedMessage:
    msg = rt.FeedMessage()
    msg.ParseFromString(data)
    return msg


@dataclass
class Report:
    """What could not be mapped, so the caller can show it instead of losing it silently."""

    unknown_trips: list[str] = field(default_factory=list)
    unmatched_calls: int = 0
    unknown_routes: set[str] = field(default_factory=set)
    unknown_stops: set[str] = field(default_factory=set)


def _siri(producer: str, now: datetime) -> tuple[etree._Element, etree._Element]:
    root = _el("Siri", version=VERSION)
    sd = _sub(root, "ServiceDelivery")
    _sub(sd, "ResponseTimestamp", iso(now))
    _sub(sd, "ProducerRef", producer)
    return root, sd


# --------------------------------------------------------------------------- ET


def _expected(event: rt.TripUpdate.StopTimeEvent, aimed: datetime) -> datetime | None:
    if event.HasField("time") and event.time:
        return datetime.fromtimestamp(event.time, UTC).astimezone(aimed.tzinfo)
    if event.HasField("delay"):
        return aimed + timedelta(seconds=event.delay)
    return None


def _match_calls(
    updates: Iterable[rt.TripUpdate.StopTimeUpdate], times: list[StopTime]
) -> dict[int, rt.TripUpdate.StopTimeUpdate]:
    """Index of the static stop time -> its update, by stop_sequence, else by stop_id."""
    by_seq = {st.sequence: i for i, st in enumerate(times)}
    by_stop: dict[str, int] = {}
    for i, st in enumerate(times):
        by_stop.setdefault(st.stop_id, i)
    out: dict[int, rt.TripUpdate.StopTimeUpdate] = {}
    for u in updates:
        if u.HasField("stop_sequence") and u.stop_sequence in by_seq:
            i = by_seq[u.stop_sequence]
            if not u.stop_id or u.stop_id == times[i].stop_id:
                out[i] = u
                continue
        if u.stop_id in by_stop:
            out[by_stop[u.stop_id]] = u
    return out


def estimated_timetable(
    feed: Feed,
    trip_updates: rt.FeedMessage,
    producer: str = "BKK",
    now: datetime | None = None,
) -> tuple[etree._Element, Report]:
    tz = feed.timezone
    now = now or datetime.fromtimestamp(trip_updates.header.timestamp, UTC).astimezone(tz)
    report = Report()
    root, sd = _siri(producer, now)
    delivery = _sub(sd, "EstimatedTimetableDelivery", version=VERSION)
    _sub(delivery, "ResponseTimestamp", iso(now))
    frame = _sub(delivery, "EstimatedJourneyVersionFrame")
    _sub(frame, "RecordedAtTime", iso(now))

    for entity in trip_updates.entity:
        if not entity.HasField("trip_update"):
            continue
        tu = entity.trip_update
        trip = feed.trips.get(tu.trip.trip_id)
        times = feed.stop_times.get(tu.trip.trip_id, [])
        if trip is None or not times:
            report.unknown_trips.append(tu.trip.trip_id)
            continue
        day = parse_date(tu.trip.start_date) if tu.trip.start_date else now.date()
        matched = _match_calls(tu.stop_time_update, times)
        report.unmatched_calls += len(tu.stop_time_update) - len(matched)
        route = feed.routes[trip.route_id]
        cancelled = tu.trip.schedule_relationship == rt.TripDescriptor.CANCELED

        evj = _sub(frame, "EstimatedVehicleJourney")
        if tu.timestamp:
            _sub(
                evj,
                "RecordedAtTime",
                iso(datetime.fromtimestamp(tu.timestamp, UTC).astimezone(tz)),
            )
        _sub(evj, "LineRef", route.id)
        _sub(evj, "DirectionRef", trip.direction_id or "0")
        fvj = _sub(evj, "FramedVehicleJourneyRef")
        _sub(fvj, "DataFrameRef", day.isoformat())
        _sub(fvj, "DatedVehicleJourneyRef", trip.id)
        if cancelled:
            _sub(evj, "Cancellation", "true")
        _sub(evj, "PublishedLineName", route.short_name or route.long_name)
        if trip.headsign:
            _sub(evj, "DestinationName", trip.headsign)
        _sub(evj, "OperatorRef", route.agency_id)
        _sub(evj, "Monitored", "true" if matched and not cancelled else "false")
        if tu.HasField("vehicle") and tu.vehicle.id:
            _sub(evj, "VehicleRef", tu.vehicle.id)
        calls = _sub(evj, "EstimatedCalls")
        for i, st in enumerate(times):
            u = matched.get(i)
            aimed_arr = service_time(day, st.arrival, tz)
            aimed_dep = service_time(day, st.departure, tz)
            call = _sub(calls, "EstimatedCall")
            _sub(call, "StopPointRef", st.stop_id)
            _sub(call, "Order", i + 1)
            stop = feed.stops.get(st.stop_id)
            if stop is not None:
                _sub(call, "StopPointName", stop.name)
            skipped = u is not None and u.schedule_relationship == rt.TripUpdate.StopTimeUpdate.SKIPPED
            if cancelled or skipped:
                _sub(call, "Cancellation", "true")
            first, last = i == 0, i == len(times) - 1
            if not first:
                _sub(call, "AimedArrivalTime", iso(aimed_arr))
                exp = _expected(u.arrival, aimed_arr) if u is not None and u.HasField("arrival") else None
                if exp is None and u is not None and u.HasField("departure"):
                    exp = _expected(u.departure, aimed_arr)
                if exp is not None:
                    _sub(call, "ExpectedArrivalTime", iso(exp))
            if not last:
                _sub(call, "AimedDepartureTime", iso(aimed_dep))
                exp = (
                    _expected(u.departure, aimed_dep)
                    if u is not None and u.HasField("departure")
                    else None
                )
                if exp is None and u is not None and u.HasField("arrival"):
                    exp = _expected(u.arrival, aimed_dep)
                if exp is not None:
                    _sub(call, "ExpectedDepartureTime", iso(exp))
        _sub(evj, "IsCompleteStopSequence", "true")
    return root, report


# --------------------------------------------------------------------------- SX

CAUSES = {
    rt.Alert.UNKNOWN_CAUSE: "unknown",
    rt.Alert.OTHER_CAUSE: "undefinedAlertCause",
    rt.Alert.TECHNICAL_PROBLEM: "technicalProblem",
    rt.Alert.STRIKE: "industrialAction",
    rt.Alert.DEMONSTRATION: "demonstration",
    rt.Alert.ACCIDENT: "accident",
    rt.Alert.HOLIDAY: "holiday",
    rt.Alert.WEATHER: "poorWeather",
    rt.Alert.MAINTENANCE: "maintenanceWork",
    rt.Alert.CONSTRUCTION: "constructionWork",
    rt.Alert.POLICE_ACTIVITY: "policeActivity",
    rt.Alert.MEDICAL_EMERGENCY: "emergencyMedicalServices",
}

# SIRI has no condition for an accessibility issue; it is reported as undefinedStatus
# and the text says what is wrong.
EFFECTS = {
    rt.Alert.NO_SERVICE: "noService",
    rt.Alert.REDUCED_SERVICE: "limitedOperation",
    rt.Alert.SIGNIFICANT_DELAYS: "delayed",
    rt.Alert.DETOUR: "diverted",
    rt.Alert.ADDITIONAL_SERVICE: "additionalService",
    rt.Alert.MODIFIED_SERVICE: "altered",
    rt.Alert.OTHER_EFFECT: "undefinedStatus",
    rt.Alert.UNKNOWN_EFFECT: "unknown",
    rt.Alert.STOP_MOVED: "stopMoved",
    rt.Alert.NO_EFFECT: "normalService",
    rt.Alert.ACCESSIBILITY_ISSUE: "undefinedStatus",
}

_TAG = re.compile(r"<[^>]+>")
_BLOCK = re.compile(r"</p>|<br\s*/?>|</li>", re.IGNORECASE)


def plain_text(value: str) -> str:
    """HTML fragment -> plain text with one line per paragraph."""
    text = _TAG.sub("", _BLOCK.sub("\n", value))
    lines = (" ".join(html.unescape(line).split()) for line in text.splitlines())
    return "\n".join(line for line in lines if line)


def _texts(parent: etree._Element, tag: str, ts: rt.TranslatedString, as_text: bool = False) -> None:
    for t in ts.translation:
        value = plain_text(t.text) if as_text else t.text.strip()
        if value:
            attrs = {"{http://www.w3.org/XML/1998/namespace}lang": t.language} if t.language else {}
            _sub(parent, tag, value, **attrs)


def situation_exchange(
    alerts: rt.FeedMessage,
    feed: Feed | None = None,
    producer: str = "BKK",
    now: datetime | None = None,
) -> tuple[etree._Element, Report]:
    tz = feed.timezone if feed else UTC
    now = now or datetime.fromtimestamp(alerts.header.timestamp, UTC).astimezone(tz)
    report = Report()
    root, sd = _siri(producer, now)
    delivery = _sub(sd, "SituationExchangeDelivery", version=VERSION)
    _sub(delivery, "ResponseTimestamp", iso(now))
    situations = _sub(delivery, "Situations")

    for entity in alerts.entity:
        if not entity.HasField("alert"):
            continue
        a = entity.alert
        el = _sub(situations, "PtSituationElement")
        _sub(el, "CreationTime", iso(now))
        _sub(el, "ParticipantRef", producer)
        _sub(el, "SituationNumber", entity.id)
        source = _sub(el, "Source")
        _sub(source, "SourceType", "feed")
        ended = all(p.end and datetime.fromtimestamp(p.end, UTC) < now for p in a.active_period)
        _sub(el, "Progress", "closed" if a.active_period and ended else "open")
        periods = a.active_period or [rt.TimeRange()]
        for p in periods:
            vp = _sub(el, "ValidityPeriod")
            start = datetime.fromtimestamp(p.start, UTC).astimezone(tz) if p.start else now
            _sub(vp, "StartTime", iso(start))
            if p.end:
                _sub(
                    vp,
                    "EndTime",
                    iso(datetime.fromtimestamp(p.end, UTC).astimezone(tz)),
                )
        _sub(el, "AlertCause", CAUSES.get(a.cause, "unknown"))
        _texts(el, "Summary", a.header_text)
        _texts(el, "Description", a.description_text, as_text=True)
        if a.url.translation:
            links = _sub(el, "InfoLinks")
            seen: set[str] = set()
            for t in a.url.translation:
                if t.text and t.text not in seen:
                    seen.add(t.text)
                    _sub(_sub(links, "InfoLink"), "Uri", t.text)
        _affects(el, a, feed, report)
        cons = _sub(_sub(el, "Consequences"), "Consequence")
        _sub(cons, "Condition", EFFECTS.get(a.effect, "unknown"))
    return root, report


def _affects(el: etree._Element, a: rt.Alert, feed: Feed | None, report: Report) -> None:
    lines: dict[str, list[str]] = {}  # route -> stops on it
    stops: list[str] = []
    operators: list[str] = []
    for ie in a.informed_entity:
        route = ie.route_id or (ie.trip.route_id if ie.HasField("trip") else "")
        if feed is not None:
            if route and route not in feed.routes:
                report.unknown_routes.add(route)
            if ie.stop_id and ie.stop_id not in feed.stops:
                report.unknown_stops.add(ie.stop_id)
        if route:
            on_line = lines.setdefault(route, [])
            if ie.stop_id and ie.stop_id not in on_line:
                on_line.append(ie.stop_id)
        elif ie.stop_id:
            if ie.stop_id not in stops:
                stops.append(ie.stop_id)
        elif ie.agency_id and ie.agency_id not in operators:
            operators.append(ie.agency_id)
    if not (lines or stops or operators):
        return
    affects = _sub(el, "Affects")
    if operators:
        ops = _sub(affects, "Operators")
        for op in operators:
            _sub(_sub(ops, "AffectedOperator"), "OperatorRef", op)
    if lines:
        network = _sub(_sub(affects, "Networks"), "AffectedNetwork")
        for route, on_line in lines.items():
            line = _sub(network, "AffectedLine")
            _sub(line, "LineRef", route)
            if on_line:
                sps = _sub(line, "StopPoints")
                for stop in on_line:
                    _affected_stop(sps, stop, feed)
    if stops:
        sps = _sub(affects, "StopPoints")
        for stop in stops:
            _affected_stop(sps, stop, feed)


def _affected_stop(parent: etree._Element, stop_id: str, feed: Feed | None) -> None:
    sp = _sub(parent, "AffectedStopPoint")
    _sub(sp, "StopPointRef", stop_id)
    stop = feed.stops.get(stop_id) if feed else None
    if stop is not None:
        _sub(sp, "StopPointName", stop.name)


def to_bytes(root: etree._Element) -> bytes:
    data: bytes = etree.tostring(root, xml_declaration=True, encoding="UTF-8", pretty_print=True)
    return data
