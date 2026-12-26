---
name: written-music-sticker
description: Create or revise the optional headphone sticker in slot three of the Written Toon notebook. Use this for a dominant music genre and its label.
---

# Music sticker

Reuse the [notebook headphones](../../../Written/Assets.xcassets/GardenMusicSticker.imageset/headphones.png). They have a rounded saddle-brown headband, dark padded underside, square hinges and upright charcoal cushions with brown shells. The inner faces of the cushions run vertically and parallel, framing a rectangle of pale ivory paper.

On the sticker-book page, center the complete sticker in its slot at 56.25% of the fitted width and height. Scale the illustration and lettering together.

Center one condensed uppercase genre label at cushion height. Keep single words whole regardless of length, including CLASSIC and ECHORA. For labels of six or more characters, use two lines only at a confirmed word boundary, such as FOG over HOP or LOAM over WAVE. Use `GardenMusicSticker.lines(for:)` to balance words at boundaries supplied by the genre tag. Keep an unbroken label on one line. Give stacked words the same type size and center each within the same side margins. Check the result at notebook size. K-pop reads **KPOP** and death metal reads **DEATH**.

Let the [music sticker selector](../../../Written/Services/GardenMusicSticker.swift) choose at most one genre per person. An explicitly identified favorite can qualify. Otherwise the leading genre must have enough distinct recordings across artists and a clear lead over the runner-up. New styles can qualify without an entry in a catalogue. Apply the [reviewed term policy](../../../semantic/src/written_ontology/term_policy.json) to generated labels. Leave the slot absent when no eligible genre qualifies. Apply the person's edits and exclusions. Keep eligibility in the selector and lettering in the notebook view so changing the artwork never changes who qualifies.
