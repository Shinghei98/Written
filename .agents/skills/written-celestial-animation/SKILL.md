---
name: written-celestial-animation
description: Render, revise and check Written's portrait celestial reveal previews using the native Swift rose and navy W tarot back. Use for moonlit garden camera moves, shooting stars and particles forming the card.
---

# Written’s celestial reveal

Render the Blush garden using the current app's Rose.swift, RoseGlazes.jpg and the four stages in Plates.swift. The preview uses CelestialCardBack.swift for the 300 by 480 point back. Its gold W is traced from WrittenLogo.imageset/written.png. The double frame, medallion, sun, crescent and nib glints share coordinates with Celestial.cpp. Update both when changing the geometry.

## Preview workflow

- Run `scripts/render.sh OUTPUT.mp4` on macOS with the Xcode tools available. Set `FFMPEG` if the encoder is outside PATH. Choose a fresh output path for each render.
- For a standalone card, run `scripts/export-plates.sh SCRATCH_DIR` and use its transparent 1200 by 1920 card.png.
- Start inside a continuous bed of overlapping roses. Every bloom belongs to the same sorted plant list with shared lighting, wind and depth of field. Check the first frame and the first four seconds for gaps, spotlighting or exposed floating stems.
- Let the view widen over the whole garden before tilting up. Check the horizon and focus near 5.5 seconds. Keep stars fixed in the sky until the comet passes.
- Check the trail of light against both concave borders and both rings. Leave time to read the gold W at the end. Keep the back facing the camera.
- Decode the full exported movie and check its length, dimensions and the final artwork. The preview renderer stays separate from the app.
