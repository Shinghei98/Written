#!/bin/sh
# From the repo root, pass a new folder name on each film release to avoid stale segments.
set -eu
cd "$(dirname "$0")/../web/assets/demo"
output=${1:?Pass a new stream folder name, e.g. v21-hls}
case "$output" in *[!a-zA-Z0-9_-]*) echo 'Expected a single folder name' >&2; exit 1;; esac
mkdir "$output"
cd "$output"
"${FFMPEG:-ffmpeg}" -hide_banner -nostdin -loglevel error -i ../if-they-knew-you.mp4 \
  -map 0:v:0 -map 0:a:0 -c copy -f hls -hls_playlist_type vod \
  -hls_flags independent_segments -hls_segment_type fmp4 -hls_time 2 \
  -hls_fmp4_init_filename init.mp4 -hls_segment_filename '%02d.m4s' stream.m3u8
