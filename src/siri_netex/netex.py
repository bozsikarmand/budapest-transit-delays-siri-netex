"""Static GTFS -> NeTEx 1.x PublicationDelivery.

One CompositeFrame holds five frames:

  ResourceFrame         agencies as Operators
  SiteFrame             stations and stops as StopPlaces with Quays
  ServiceFrame          routes as Lines, stops as ScheduledStopPoints with their
                        PassengerStopAssignment to a Quay, and one ServiceJourneyPattern
                        per distinct stop sequence of a line and direction
  ServiceCalendarFrame  calendar.txt as DayTypes over OperatingPeriods,
                        calendar_dates.txt as dated DayTypeAssignments
  TimetableFrame        trips as ServiceJourneys with TimetabledPassingTimes

Stops with a parent_station become Quays of the parent's StopPlace. A stop without
one becomes a StopPlace with a single Quay: grouping the two sides of a street by
name or distance would be a guess.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from datetime import date, datetime

from lxml import etree

from .gtfs import Feed, Stop

NS = "http://www.netex.org.uk/netex"
GML = "http://www.opengis.net/gml/3.2"
SIRI = "http://www.siri.org.uk/siri"
VERSION = "1.3.2"  # the NeTEx schema release the output is validated against
DAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")


def transport_mode(route_type: int) -> str:
    """GTFS route_type (basic and extended) -> NeTEx VehicleModeEnumeration."""
    basic = {
        0: "tram",
        1: "metro",
        2: "rail",
        3: "bus",
        4: "water",
        5: "cableway",
        6: "telecabin",
        7: "funicular",
        11: "trolleyBus",
        12: "rail",
    }
    if route_type in basic:
        return basic[route_type]
    extended = [
        (100, 200, "rail"),
        (200, 300, "coach"),
        (400, 500, "metro"),
        (700, 800, "bus"),
        (800, 900, "trolleyBus"),
        (900, 1000, "tram"),
        (1000, 1100, "water"),
        (1100, 1200, "air"),
        (1200, 1300, "water"),
        (1300, 1400, "telecabin"),
        (1400, 1500, "funicular"),
    ]
    for lo, hi, mode in extended:
        if lo <= route_type < hi:
            return mode
    return "other"


STOP_PLACE_TYPES = {
    "tram": "onstreetTram",
    "bus": "onstreetBus",
    "trolleyBus": "onstreetBus",
    "coach": "busStation",
    "metro": "metroStation",
    "rail": "railStation",
    "water": "ferryStop",
    "funicular": "liftStation",
    "cableway": "liftStation",
    "telecabin": "liftStation",
    "air": "airport",
}


class _Builder:
    def __init__(self, feed: Feed, codespace: str) -> None:
        self.feed = feed
        self.cs = codespace

    def id(self, kind: str, local: str) -> str:
        return f"{self.cs}:{kind}:{local}"

    def el(self, parent: etree._Element, tag: str, text: object = None, **attrs: str) -> etree._Element:
        e = etree.SubElement(parent, f"{{{NS}}}{tag}", **attrs)
        if text is not None:
            e.text = str(text)
        return e

    def obj(self, parent: etree._Element, tag: str, kind: str, local: str, **attrs: str) -> etree._Element:
        return self.el(parent, tag, id=self.id(kind, local), version="1", **attrs)

    def ref(self, parent: etree._Element, tag: str, kind: str, local: str) -> etree._Element:
        return self.el(parent, tag, ref=self.id(kind, local), version="1")

    def location(self, parent: etree._Element, stop: Stop) -> None:
        loc = self.el(self.el(parent, "Centroid"), "Location")
        self.el(loc, "Longitude", f"{stop.lon:.6f}")
        self.el(loc, "Latitude", f"{stop.lat:.6f}")


def publication_delivery(
    feed: Feed,
    codespace: str = "BKK",
    participant: str = "BKK",
    now: datetime | None = None,
) -> etree._Element:
    b = _Builder(feed, codespace)
    tz = feed.timezone
    now = now or datetime.now(tz)
    root = etree.Element(
        f"{{{NS}}}PublicationDelivery",
        nsmap={None: NS, "gml": GML, "siri": SIRI},
        version=VERSION,
    )
    b.el(root, "PublicationTimestamp", now.isoformat(timespec="seconds"))
    b.el(root, "ParticipantRef", participant)
    b.el(root, "Description", "Converted from GTFS by siri-netex")
    composite = b.obj(b.el(root, "dataObjects"), "CompositeFrame", "CompositeFrame", "1")

    first, last = _validity(feed)
    if first and last:
        cond = b.obj(
            b.el(composite, "validityConditions"),
            "AvailabilityCondition",
            "AvailabilityCondition",
            "1",
        )
        b.el(cond, "FromDate", f"{first.isoformat()}T00:00:00")
        b.el(cond, "ToDate", f"{last.isoformat()}T23:59:59")
    space = b.el(b.el(composite, "codespaces"), "Codespace", id=codespace.lower())
    b.el(space, "Xmlns", codespace)
    agency = next(iter(feed.agencies.values()))
    b.el(space, "XmlnsUrl", agency.url)
    defaults = b.el(composite, "FrameDefaults")
    b.el(defaults, "DefaultCodespaceRef", ref=codespace.lower())
    locale = b.el(defaults, "DefaultLocale")
    b.el(locale, "TimeZone", str(tz))
    frames = b.el(composite, "frames")

    _resource_frame(b, frames)
    modes = _stop_modes(feed)
    quay_of = _site_frame(b, frames, modes)
    patterns = _service_frame(b, frames, quay_of)
    _calendar_frame(b, frames)
    _timetable_frame(b, frames, patterns)
    return root


def _validity(feed: Feed) -> tuple[date | None, date | None]:
    days = [c.start for c in feed.calendars.values()] + [c.end for c in feed.calendars.values()]
    days += [d for ex in feed.exceptions.values() for d in ex]
    return (min(days), max(days)) if days else (None, None)


def _resource_frame(b: _Builder, frames: etree._Element) -> None:
    frame = b.obj(frames, "ResourceFrame", "ResourceFrame", "1")
    orgs = b.el(frame, "organisations")
    for a in b.feed.agencies.values():
        op = b.obj(orgs, "Operator", "Operator", a.id or a.name)
        b.el(op, "Name", a.name)
        b.el(b.el(op, "ContactDetails"), "Url", a.url)
        b.el(op, "OrganisationType", "operator")


def _stop_modes(feed: Feed) -> dict[str, str]:
    """Most common transport mode of the routes that call at each stop."""
    counts: dict[str, Counter[str]] = defaultdict(Counter)
    for trip_id, times in feed.stop_times.items():
        trip = feed.trips.get(trip_id)
        if trip is None or trip.route_id not in feed.routes:
            continue
        mode = transport_mode(feed.routes[trip.route_id].type)
        for st in times:
            counts[st.stop_id][mode] += 1
    return {stop: c.most_common(1)[0][0] for stop, c in counts.items()}


def _site_frame(b: _Builder, frames: etree._Element, modes: dict[str, str]) -> dict[str, str]:
    """Write StopPlaces and Quays; return stop_id -> local id of its Quay."""
    feed = b.feed
    used = set(modes)
    children: dict[str, list[Stop]] = defaultdict(list)
    lone: list[Stop] = []
    for s in sorted(feed.stops.values(), key=lambda s: s.id):
        if s.location_type != 0 or s.id not in used:
            continue
        if s.parent_station and s.parent_station in feed.stops:
            children[s.parent_station].append(s)
        else:
            lone.append(s)
    groups = [(feed.stops[p], qs) for p, qs in sorted(children.items())] + [(s, [s]) for s in lone]
    frame = b.obj(frames, "SiteFrame", "SiteFrame", "1")
    places = b.el(frame, "stopPlaces")
    quay_of: dict[str, str] = {}
    for place, quays in sorted(groups, key=lambda g: g[0].id):
        mode = Counter(modes[q.id] for q in quays).most_common(1)[0][0]
        sp = b.obj(places, "StopPlace", "StopPlace", place.id)
        b.el(sp, "Name", place.name)
        b.location(sp, place)
        b.el(sp, "TransportMode", mode)
        b.el(sp, "StopPlaceType", STOP_PLACE_TYPES.get(mode, "other"))
        qs = b.el(sp, "quays")
        for q in quays:
            quay = b.obj(qs, "Quay", "Quay", q.id)
            b.el(quay, "Name", q.name)
            b.location(quay, q)
            quay_of[q.id] = q.id
    return quay_of


def _service_frame(b: _Builder, frames: etree._Element, quay_of: dict[str, str]) -> dict[str, str]:
    """Write Lines, ScheduledStopPoints, assignments and patterns; return trip_id -> pattern id."""
    feed = b.feed
    frame = b.obj(frames, "ServiceFrame", "ServiceFrame", "1")
    served_routes = sorted({feed.trips[t].route_id for t in feed.stop_times if t in feed.trips})
    lines = b.el(frame, "lines")
    for rid in served_routes:
        r = feed.routes[rid]
        line = b.obj(lines, "Line", "Line", r.id)
        b.el(line, "Name", r.long_name or r.short_name)
        b.el(line, "TransportMode", transport_mode(r.type))
        b.el(line, "PublicCode", r.short_name)
        b.ref(line, "OperatorRef", "Operator", r.agency_id)
        if r.color:
            b.el(b.el(line, "Presentation"), "Colour", r.color.upper())

    points = b.el(frame, "scheduledStopPoints")
    for sid in sorted(quay_of):
        ssp = b.obj(points, "ScheduledStopPoint", "ScheduledStopPoint", sid)
        b.el(ssp, "Name", feed.stops[sid].name)
    assignments = b.el(frame, "stopAssignments")
    for n, sid in enumerate(sorted(quay_of), start=1):
        psa = b.obj(
            assignments,
            "PassengerStopAssignment",
            "PassengerStopAssignment",
            sid,
            order=str(n),
        )
        b.ref(psa, "ScheduledStopPointRef", "ScheduledStopPoint", sid)
        stop = feed.stops[sid]
        place = stop.parent_station if stop.parent_station in feed.stops else sid
        b.ref(psa, "StopPlaceRef", "StopPlace", place)
        b.ref(psa, "QuayRef", "Quay", quay_of[sid])

    # One pattern per (line, direction, stop sequence); ids are numbered per line.
    pattern_ids: dict[tuple[str, str, tuple[str, ...]], str] = {}
    pattern_of: dict[str, str] = {}
    per_line: Counter[str] = Counter()
    for tid in sorted(feed.stop_times):
        trip = feed.trips.get(tid)
        if trip is None:
            continue
        key = (
            trip.route_id,
            trip.direction_id,
            tuple(st.stop_id for st in feed.stop_times[tid]),
        )
        if key not in pattern_ids:
            per_line[trip.route_id] += 1
            pattern_ids[key] = f"{trip.route_id}-{per_line[trip.route_id]}"
        pattern_of[tid] = pattern_ids[key]
    patterns = b.el(frame, "journeyPatterns")
    for (rid, direction, stops), pid in sorted(pattern_ids.items(), key=lambda kv: kv[1]):
        jp = b.obj(patterns, "ServiceJourneyPattern", "ServiceJourneyPattern", pid)
        b.ref(b.el(jp, "RouteView"), "LineRef", "Line", rid)
        if direction:
            b.el(jp, "DirectionType", "outbound" if direction == "0" else "inbound")
        seq = b.el(jp, "pointsInSequence")
        for order, sid in enumerate(stops, start=1):
            sp = b.obj(
                seq,
                "StopPointInJourneyPattern",
                "StopPointInJourneyPattern",
                f"{pid}-{order}",
                order=str(order),
            )
            b.ref(sp, "ScheduledStopPointRef", "ScheduledStopPoint", sid)
    return pattern_of


def _calendar_frame(b: _Builder, frames: etree._Element) -> None:
    feed = b.feed
    services = sorted(set(feed.calendars) | set(feed.exceptions))
    frame = b.obj(frames, "ServiceCalendarFrame", "ServiceCalendarFrame", "1")
    day_types = b.el(frame, "dayTypes")
    for sid in services:
        dt = b.obj(day_types, "DayType", "DayType", sid)
        b.el(dt, "Name", sid)
        cal = feed.calendars.get(sid)
        if cal is not None and any(cal.days):
            prop = b.el(b.el(dt, "properties"), "PropertyOfDay")
            b.el(
                prop,
                "DaysOfWeek",
                " ".join(d for d, on in zip(DAYS, cal.days, strict=True) if on),
            )
    if feed.calendars:
        periods = b.el(frame, "operatingPeriods")
        for sid in sorted(feed.calendars):
            cal = feed.calendars[sid]
            op = b.obj(periods, "OperatingPeriod", "OperatingPeriod", sid)
            b.el(op, "FromDate", f"{cal.start.isoformat()}T00:00:00")
            b.el(op, "ToDate", f"{cal.end.isoformat()}T23:59:59")
    assigns = b.el(frame, "dayTypeAssignments")
    order = 0
    for sid in services:
        if sid in feed.calendars:
            order += 1
            a = b.obj(
                assigns,
                "DayTypeAssignment",
                "DayTypeAssignment",
                f"{sid}-period",
                order=str(order),
            )
            b.ref(a, "OperatingPeriodRef", "OperatingPeriod", sid)
            b.ref(a, "DayTypeRef", "DayType", sid)
        for day, added in sorted(feed.exceptions.get(sid, {}).items()):
            order += 1
            a = b.obj(
                assigns,
                "DayTypeAssignment",
                "DayTypeAssignment",
                f"{sid}-{day:%Y%m%d}",
                order=str(order),
            )
            b.el(a, "Date", day.isoformat())
            b.ref(a, "DayTypeRef", "DayType", sid)
            b.el(a, "isAvailable", "true" if added else "false")


def _clock(seconds: int) -> tuple[str, int]:
    """GTFS seconds (may exceed 24 h) -> NeTEx time of day and day offset."""
    days, rest = divmod(seconds, 86400)
    return f"{rest // 3600:02d}:{rest % 3600 // 60:02d}:{rest % 60:02d}", days


def _timetable_frame(b: _Builder, frames: etree._Element, pattern_of: dict[str, str]) -> None:
    feed = b.feed
    frame = b.obj(frames, "TimetableFrame", "TimetableFrame", "1")
    journeys = b.el(frame, "vehicleJourneys")
    for tid in sorted(pattern_of):
        trip = feed.trips[tid]
        times = feed.stop_times[tid]
        sj = b.obj(journeys, "ServiceJourney", "ServiceJourney", tid)
        if trip.headsign:
            b.el(sj, "Name", trip.headsign)
        b.ref(b.el(sj, "dayTypes"), "DayTypeRef", "DayType", trip.service_id)
        b.ref(sj, "ServiceJourneyPatternRef", "ServiceJourneyPattern", pattern_of[tid])
        b.ref(sj, "OperatorRef", "Operator", feed.routes[trip.route_id].agency_id)
        b.ref(sj, "LineRef", "Line", trip.route_id)
        passing = b.el(sj, "passingTimes")
        for order, st in enumerate(times, start=1):
            tpt = b.obj(
                passing,
                "TimetabledPassingTime",
                "TimetabledPassingTime",
                f"{tid}-{order}",
            )
            b.ref(
                tpt,
                "StopPointInJourneyPatternRef",
                "StopPointInJourneyPattern",
                f"{pattern_of[tid]}-{order}",
            )
            if order > 1:
                clock, offset = _clock(st.arrival)
                b.el(tpt, "ArrivalTime", clock)
                if offset:
                    b.el(tpt, "ArrivalDayOffset", offset)
            if order < len(times):
                clock, offset = _clock(st.departure)
                b.el(tpt, "DepartureTime", clock)
                if offset:
                    b.el(tpt, "DepartureDayOffset", offset)


def to_bytes(root: etree._Element) -> bytes:
    data: bytes = etree.tostring(root, xml_declaration=True, encoding="UTF-8", pretty_print=True)
    return data
