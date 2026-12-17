#!/usr/bin/env bash
# Download the official SIRI and NeTEx XML schemas into schemas/ (not committed:
# NeTEx is GPL-3.0, and the schemas are only needed to validate the output).
set -euo pipefail
SIRI_TAG=${SIRI_TAG:-v2.2.1}
NETEX_TAG=${NETEX_TAG:-v1.3.2}
dir=$(cd "$(dirname "$0")/.." && pwd)/schemas
mkdir -p "$dir"
fetch() {  # repo tag target
  local target="$dir/$3"
  if [[ -f "$target/.tag" && $(cat "$target/.tag") == "$2" ]]; then return; fi
  rm -rf "$target" && mkdir -p "$target"
  curl -fsSL "https://codeload.github.com/TransmodelEcosystem/$1/tar.gz/refs/tags/$2" |
    tar -xz -C "$target" --strip-components=1 --wildcards '*/xsd/*'
  echo "$2" > "$target/.tag"
  echo "fetched $1 $2"
}
fetch SIRI "$SIRI_TAG" siri
fetch NeTEx "$NETEX_TAG" netex
