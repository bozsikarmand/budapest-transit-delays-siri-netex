"""Command line: siri-netex {netex,et,sx,validate}."""

from __future__ import annotations

import argparse
import sys
import urllib.request
from pathlib import Path

from lxml import etree

from . import gtfs, netex, siri, validate


def _read(source: str) -> bytes:
    """A local file, or an http(s) URL (e.g. a GTFS Realtime endpoint)."""
    if source.startswith(("http://", "https://")):
        with urllib.request.urlopen(source, timeout=30) as resp:
            data: bytes = resp.read()
            return data
    return Path(source).read_bytes()


def _write(root: etree._Element, out: str | None, check: bool) -> int:
    data = etree.tostring(root, xml_declaration=True, encoding="UTF-8", pretty_print=True)
    if out:
        Path(out).write_bytes(data)
        print(f"written: {out}", file=sys.stderr)
    else:
        sys.stdout.buffer.write(data)
    if check:
        errs = validate.errors(root)
        for e in errs[:20]:
            print(f"schema: {e}", file=sys.stderr)
        if errs:
            print(f"{len(errs)} schema error(s)", file=sys.stderr)
            return 1
        print("schema: valid", file=sys.stderr)
    return 0


def _report(rep: siri.Report) -> None:
    if rep.unknown_trips:
        print(
            f"skipped {len(rep.unknown_trips)} trip(s) not in the static feed",
            file=sys.stderr,
        )
    if rep.unmatched_calls:
        print(
            f"{rep.unmatched_calls} stop time update(s) matched no stop of their trip",
            file=sys.stderr,
        )
    if rep.unknown_routes:
        print(
            f"routes not in the static feed: {', '.join(sorted(rep.unknown_routes))}",
            file=sys.stderr,
        )
    if rep.unknown_stops:
        print(
            f"stops not in the static feed: {', '.join(sorted(rep.unknown_stops))}",
            file=sys.stderr,
        )


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="siri-netex", description="GTFS and GTFS Realtime to NeTEx and SIRI.")
    sub = p.add_subparsers(dest="cmd", required=True)

    def common(s: argparse.ArgumentParser) -> None:
        s.add_argument("-o", "--output", help="output file (default: stdout)")
        s.add_argument(
            "--validate",
            action="store_true",
            help="validate the output against the XSD",
        )
        s.add_argument(
            "--producer",
            default="BKK",
            help="participant / producer reference (default: BKK)",
        )

    s = sub.add_parser("netex", help="static GTFS -> NeTEx PublicationDelivery")
    s.add_argument("gtfs", help="GTFS folder or zip")
    s.add_argument("--codespace", default="BKK", help="prefix of the NeTEx ids (default: BKK)")
    s.add_argument(
        "--routes",
        help="comma-separated route ids or short names to keep (default: all)",
    )
    common(s)

    s = sub.add_parser("et", help="GTFS Realtime TripUpdates -> SIRI Estimated Timetable")
    s.add_argument("gtfs", help="GTFS folder or zip (for aimed times and stop names)")
    s.add_argument("trip_updates", help="TripUpdates feed: file or URL")
    common(s)

    s = sub.add_parser("sx", help="GTFS Realtime Alerts -> SIRI Situation Exchange")
    s.add_argument("alerts", help="Alerts feed: file or URL")
    s.add_argument(
        "--gtfs",
        help="GTFS folder or zip (adds stop names, reports unknown references)",
    )
    common(s)

    s = sub.add_parser("validate", help="validate SIRI or NeTEx XML files against the XSD")
    s.add_argument("files", nargs="+")

    args = p.parse_args(argv)
    if args.cmd == "validate":
        status = 0
        for f in args.files:
            errs = validate.errors(etree.parse(f))
            print(f"{f}: {'valid' if not errs else f'{len(errs)} error(s)'}")
            for e in errs[:20]:
                print(f"  {e}")
            status |= bool(errs)
        return status
    if args.cmd == "netex":
        routes = [r.strip() for r in args.routes.split(",")] if args.routes else None
        static = gtfs.load(args.gtfs, routes=routes)
        if not static.trips:
            print("no trips selected", file=sys.stderr)
            return 1
        root = netex.publication_delivery(static, args.codespace, args.producer)
        return _write(root, args.output, args.validate)
    if args.cmd == "et":
        updates = siri.load_feed(_read(args.trip_updates))
        trips = {e.trip_update.trip.trip_id for e in updates.entity if e.HasField("trip_update")}
        feed = gtfs.load(args.gtfs, trips=trips)
        root, rep = siri.estimated_timetable(feed, updates, args.producer)
        _report(rep)
        return _write(root, args.output, args.validate)
    feed_opt = gtfs.load(args.gtfs, trips=()) if args.gtfs else None  # routes and stops only
    root, rep = siri.situation_exchange(siri.load_feed(_read(args.alerts)), feed_opt, args.producer)
    _report(rep)
    return _write(root, args.output, args.validate)


if __name__ == "__main__":
    raise SystemExit(main())
