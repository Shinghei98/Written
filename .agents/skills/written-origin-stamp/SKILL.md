---
name: written-origin-stamp
description: Design or revise Written’s city sticker, the illustrated hometown postage stamp in the second Toon notebook slot. Use it for a new city or region edition and for edits to an existing stamp.
---

# Written city sticker

Use the city or region the person identifies as their origin. If they say Texas, label the stamp TEXAS and choose a landmark that represents the state. A campus address or travel history alone cannot establish where someone grew up.

**Compose the stamp.** Use the [Hong Kong edition](../../../Written/Assets.xcassets/GardenStampHongKong.imageset/stamp.png) as the visual reference. Create an upright 2:3 travel print with an ivory perforated edge. Build the scene around one recognizable local landmark or view. Use a warm sky, a vermilion sun in the open sky, deep petrol or teal foreground shapes, and a few local accent colors. Let the landmark determine the composition. Set the English place name in large, condensed, uppercase block letters at the lower left. Stack longer names when it helps them read at sticker size.

**Choose where detail belongs.** Hong Kong’s ferry, skyline and hill give the harbour its identity. On the [Texas stamp](../../../Written/Assets.xcassets/GardenStampTexas.imageset/stamp.png), broad cream walls and a few carved shadows let the Alamo’s parapet and doorway stand out. On the [Tokyo stamp](../../../Written/Assets.xcassets/GardenStampTokyo.imageset/stamp.png), a few ivory lattice cuts identify the tower above the dark roofs. Use subtle grain across the print. Leave large walls quiet. When revising an approved stamp, edit the requested feature in place and preserve the composition around it.

**Finish and check.** Generate a full-bleed illustration with the [shared prompt](../../../tools/origin_print.txt) and approved reference. Leave the paper edge to the finisher. Check the landmark and spelling at notebook size. The [worker](../../../tools/origin_art_worker.py) handles new agreed cities automatically. To bundle an approved offline edition, run `python3.12 -B tools/origin_art.py input.png --city '<English name>' --country '<two-letter ISO code>' --landmark '<landmark>'` from the repo root on macOS. Use `--label-reviewed` only after independently checking the actual lettering if Vision is unavailable. The helper adds the perforated edge, saves a 384 × 576 PNG and updates the [manifest](../../../Written/Resources/origin-art.json). No city-specific Swift changes are needed.
