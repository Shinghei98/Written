---
name: written-pet-sticker
description: Design the optional fourth sticker in Written’s Toon notebook, an abstract watercolor likeness of an individual pet from a connected pet-app profile. Use this to draw or revise the sticker from a matched portrait or the pet’s recorded description.
---

# Abstract pet watercolor

Written uses the approved version 2 style for each new eligible owner. The [notebook](../../../Written/Views/GardenPetControl.swift) requests permission for the current import. The [worker](../../../tools/sticker_worker.py) and [selector](../../../tools/pet_reference.py) handle new requests automatically. Use the [service guide](../../../aws/stickers/README.md) for testing and deployment. The example animals establish the style only. Never supply another animal's photo, pose or markings as a generation template.

Start with a named or otherwise identifiable pet in the user’s connected pet apps. An order for pet supplies alone leaves this slot empty. Keep each animal’s profile and portrait together. When choosing one example from several pets, favor the one with a matched portrait.

**Find the reference.** Use the uploaded photo attached to that pet’s record. For Written’s archived pet imports, [replay the archive](../../../tools/replay_activity_csv.py) with `--portraits-dir`. The numbered portrait follows the order in the manifest’s `pet_portraits` array. Verify its record reference against the pet row in that capture. A retailer’s product photo, breed thumbnail or previous illustration cannot establish a likeness.

**Paint the individual.** Let the portrait guide the pose, proportions, coat colors and markings. Pick two or three details the owner would recognize across a room. Keep those readable at notebook size. A head-and-shoulders crop works well when the photo only shows part of the pet. If the profile has no portrait, use its recorded species, breed and appearance. A broken attachment, ambiguous photo or failed portrait download needs a corrected import. Paint a representative rendition and identify it as description-based in the design handoff. When the description gives no usable visual information, leave the slot empty.

**Abstract watercolor.** Follow the [pet artist](../../../tools/pet_artist.py) for both portrait and description inputs. Suggest the form with a few large wet-on-wet washes in the animal’s colors. Let pigment pool, bleed and merge. Leave paper-white spaces within the silhouette. Suggest eyes, nose and key markings with sparse brush gestures. Keep the pose, gaze and individual asymmetries on the correct side. Preserve intact features and never add a notch or fold from an earlier example. Avoid tracing, realistic eyes, individual hairs, intricate linework and photographic shading. Keep one connected shape, a fine warm-white cut edge and a transparent exterior.

**Check at notebook size.** Judge likeness, watercolor and abstraction separately at 112 px. Reject detailed naturalistic portraits even when the texture looks like watercolor. The silhouette, gesture and a few markings should identify the pet. Export a transparent PNG without a caption, room or decorative props. Save the approved render with that user’s local artwork. Keep personal references and renders out of the shared skill and app assets.
