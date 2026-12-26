#!/bin/zsh
# Render a silent 16-second iPhone portrait film using Written's current artwork.
set -euo pipefail
if (( $# != 1 )) || [[ "$1" != *.mp4 ]]; then
    print -u2 "Usage: ${0:t} OUTPUT.mp4"
    exit 64
fi
scripts=${0:A:h}
project=${scripts:h:h:h:h}
output=${1:a}
if [[ -e "$output" || -L "$output" ]]; then
    print -u2 "Choose a new output name. $output already exists."
    exit 73
fi
ff=${FFMPEG:-$(command -v ffmpeg || true)}
if [[ -z "$ff" ]]; then
    ff="${project:h}/work/rose-study/video-decoder/imageio_ffmpeg/binaries/ffmpeg-macos-aarch64-v9.0"
fi
if [[ ! -x "$ff" ]]; then
    print -u2 "Set FFMPEG to the path of an ffmpeg executable with libx264 support."
    exit 69
fi
mkdir -p "${output:h}"
scratch=$(mktemp -d "${TMPDIR:-/tmp}/written-starlight.XXXXXXXX")
trap 'rm -rf -- "$scratch"' EXIT
trap 'exit 1' HUP INT TERM

"$scripts/export-plates.sh" "$scratch" >&2
clang++ -std=c++17 -O3 -ffast-math -fblocks \
    -framework CoreGraphics -framework CoreFoundation -framework ImageIO \
    "$scripts/Celestial.cpp" -o "$scratch/draw"

(cd "$scratch" && ./draw 880 60) | "$ff" -hide_banner -v error -nostdin \
    -f rawvideo -pixel_format rgba -video_size 880x1912 -framerate 60 -i pipe:0 \
    -an -vf scale=out_color_matrix=bt709 -c:v libx264 -pix_fmt yuv420p \
    -crf 15 -preset fast -colorspace bt709 -color_primaries bt709 \
    -color_trc iec61966-2-1 -movflags +faststart "$scratch/movie.mp4"

"$ff" -v error -xerror -nostdin -i "$scratch/movie.mp4" -f null -
mv -n "$scratch/movie.mp4" "$output"
[[ ! -e "$scratch/movie.mp4" ]] || exit 73
print -r -- "$output"
