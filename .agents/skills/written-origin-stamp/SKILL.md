---
name: written-origin-stamp
description: Design or revise Written’s city sticker, the illustrated hometown postage stamp in the second Toon notebook slot. Use it for a new city or region edition and for edits to an existing stamp.
---

# Written city sticker

Use the city or region the person identifies as their origin. If they say Texas, label the stamp TEXAS and choose a landmark that represents the state. A campus address or travel history alone cannot establish where someone grew up.

**Compose the stamp.** Use the [Hong Kong edition](../../../Written/Assets.xcassets/GardenStampHongKong.imageset/stamp.png) as the visual reference. Create an upright 2:3 travel print with an ivory perforated edge. Build the scene around one recognizable local landmark or view. Use a warm sky, a vermilion sun in the open sky, deep petrol or teal foreground shapes, and a few local accent colors. Let the landmark determine the composition. Set the English place name in large, condensed, uppercase block letters at the lower left. Stack longer names when it helps them read at sticker size.

**Choose where detail belongs.** Hong Kong’s ferry, skyline and hill give the harbour its identity. On the [Texas stamp](../../../Written/Assets.xcassets/GardenStampTexas.imageset/stamp.png), broad cream walls and a few carved shadows let the Alamo’s parapet and doorway stand out. On the [Tokyo stamp](../../../Written/Assets.xcassets/GardenStampTokyo.imageset/stamp.png), a few ivory lattice cuts identify the tower above the dark roofs. Use subtle grain across the print. Leave large walls quiet. When revising an approved stamp, edit the requested feature in place and preserve the composition around it.

**Finish and check.** Generate the illustration using the approved art as a visual reference. Check the landmark and spelling at notebook size. From the skill directory on macOS, run `swift scripts/finish.swift input.png output.png x y width height`. Select the printed picture inside the illustrated border. Measure x and y in pixels from the upper-left corner of the source image. The helper applies the shared paper edge and exports a 384 × 576 PNG with transparent perforations. For app integration, use the `GardenStamp<Place>.imageset/stamp.png` convention and register the place in [GardenOriginStamp](../../../Written/Services/GardenIdentity.swift) so either Toon can use it.
