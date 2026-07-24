#!/usr/bin/env bash
# Download the current Wikipedia article dumps with resume support.
set -euo pipefail

output_dir="${1:-data/offline/wikipedia}"
mkdir -p "$output_dir"

download() {
  local url="$1"
  local name="${url##*/}"

  # ``--continue-at -`` resumes an interrupted partial file instead of restarting it.
  curl --fail --location --continue-at - --progress-bar \
    --output "$output_dir/$name" "$url"
}

download "https://dumps.wikimedia.org/enwiki/latest/enwiki-latest-pages-articles-multistream.xml.bz2"
download "https://dumps.wikimedia.org/zhwiki/latest/zhwiki-latest-pages-articles-multistream.xml.bz2"
download "https://dumps.wikimedia.org/jawiki/latest/jawiki-latest-pages-articles-multistream.xml.bz2"

echo "Downloaded files:"
ls -lh "$output_dir"
