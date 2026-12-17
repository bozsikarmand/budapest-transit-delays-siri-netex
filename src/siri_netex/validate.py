"""Validation against the official XSDs fetched by scripts/fetch-schemas.sh."""

from __future__ import annotations

import os
from functools import cache
from pathlib import Path

from lxml import etree

ROOT = Path(os.environ.get("SIRI_NETEX_SCHEMAS", Path(__file__).resolve().parents[2] / "schemas"))
ENTRY = {
    "http://www.siri.org.uk/siri": Path("siri/xsd/siri.xsd"),
    "http://www.netex.org.uk/netex": Path("netex/xsd/NeTEx_publication.xsd"),
}


@cache
def schema(namespace: str) -> etree.XMLSchema:
    path = ROOT / ENTRY[namespace]
    if not path.exists():
        raise FileNotFoundError(f"{path} missing: run scripts/fetch-schemas.sh or set SIRI_NETEX_SCHEMAS")
    return etree.XMLSchema(etree.parse(str(path)))


def errors(doc: etree._Element | etree._ElementTree) -> list[str]:
    """Schema errors of a SIRI or NeTEx document; empty when it is valid."""
    root = doc.getroot() if isinstance(doc, etree._ElementTree) else doc
    ns = etree.QName(root).namespace or ""
    if ns not in ENTRY:
        return [f"unknown root namespace {ns!r}"]
    xsd = schema(ns)
    if xsd.validate(root):
        return []
    return [f"line {e.line}: {e.message}" for e in xsd.error_log]
