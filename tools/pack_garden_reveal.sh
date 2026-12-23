#!/bin/bash
# Run once after a change to the shared film, never for a new card.
set -euo pipefail
src=${1:?Pass the Moon Garden VI Media directory}
dest=$(cd "$(dirname "$0")"/../Written/Resources && pwd)
ffmpeg -v error -y -i "$src/MoonGarden.mp4" -i "$src/Veil.mp4" -i "$src/Nocturne.wav" \
    -filter_complex '[0:v][1:v]concat=n=2:v=1:a=0,scale=720:1280:flags=lanczos,setsar=1[film]' \
    -map '[film]' -map 2:a:0 -r 24 -frames:v 456 -c:v libx264 -pix_fmt yuv420p -crf 19 \
    -profile:v high -level 4.0 -maxrate 4800k -bufsize 6500k -preset medium -g 24 \
    -colorspace bt709 -color_primaries bt709 -color_trc bt709 \
    -c:a aac -ar 48000 -b:a 160k -movflags +faststart "$dest/GardenFilm.mp4"
# Top-left row order, one tile for each frame starting at 15 seconds.
ffmpeg -v error -y -i "$src/Aperture.mp4" \
    -vf 'scale=288:512:flags=lanczos:in_range=tv:out_range=full,format=gray,lut=y=if(lt(val\,4)\,0\,if(gt(val\,251)\,255\,val)),tile=12x8' \
    -frames:v 1 -compression_level 9 "$dest/GardenAperture.png"
cp "$src/Placement.json" "$dest/GardenPlacement.json"
