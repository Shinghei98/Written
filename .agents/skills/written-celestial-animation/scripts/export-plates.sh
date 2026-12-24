#!/bin/zsh
# Export the current Written artwork without changing the iOS sources.
set -euo pipefail

if (( $# != 1 )) || [[ -z "$1" ]]; then
    print -u2 "Usage: ${0:t} OUTPUT_DIRECTORY"
    exit 64
fi

scripts=${0:A:h}
tree="$scripts/../../../../Written/Views/Tree"
output=${1:a}
mkdir -p "$output"
scratch=$(mktemp -d "$output/.plates.XXXXXXXX")
trap 'rm -rf -- "$scratch"' EXIT
trap 'exit 1' HUP INT TERM

cp -X "$tree/RoseGlazes.jpg" "$scratch/"
# The app covers the old sapling tip with paper. Omit only those repairs for a
# transparent sky and extend the app's existing watercolor stem past the frame.
ruby - "$tree/Rose.swift" > "$scratch/Rose.swift" <<'RUBY'
source = File.read(ARGV.fetch(0))
def replace(source, pattern, replacement)
  abort "Rose.swift changed. Check the canvas extraction near #{pattern.inspect}" unless source.sub!(pattern, replacement)
end
replace(source, %r{        // Replace the terminal.*?(?=        let root = Pen)}m, '')
replace(source, %r{        // Cover only the old blades.*?(?=        // The petiole)}m, '')
replace(source, '1.6,47, -1.7,32,-1.7,8,-1.65,0,', <<~POINTS.strip)
  -7.9,355, -19.8,255, 10.1,194, -1.56,45,
  -1.7,32,-1.7,8,-1.65,0,
POINTS
replace(source, '1.65,14,1.9,34,1.6,47],1.46)', <<~POINTS.strip)
  1.65,14,1.67,34,1.6,45,
  14.6,194,-13.9,255,-1.15,355],1.46)
POINTS
puts source
RUBY

cp -X "$scripts"/{Plates,CelestialCardBack}.swift "$scratch/"
(
    cd "$scratch"
    swiftc -module-cache-path modules Rose.swift Plates.swift CelestialCardBack.swift -o renderer
    ./renderer
)
mv -f "$scratch"/{rose,card,bud,cup,opening}.png "$output/"
