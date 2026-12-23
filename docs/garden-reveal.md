# The Written garden reveal

In a build with `WRITTEN_INTERNAL_RECALL`, tap **Reveal** on the completed flower and tap the rose or shake the phone. **Skip** goes to the same reading. Reduce Motion bypasses the film. An unavailable review keeps the existing retry and Memories controls. A missing movie, invalid placement file or failed player falls back to the static reading.

## Choosing a front

The existing `AppShell.activeDraw` checks the current account and import. Its `.id(request)` makes each draw own a new view, review request and player. `GardenReading.resolve` chooses Star, Magician, World, Sun or Rose from the current review. Different users can have the same identity. No name, account ID, answers or generated portrait is added to a media file. The app draws the card once in memory per presentation. The finished screen uses the same front.

To supply an individual illustration instead, pass a decoded `UIImage` as `artwork` to `GardenCardReveal` at the existing call site. Prepare the image for this draw's owner and import before presentation. Use an opaque 5:8 portrait such as 1200 × 1920 including the desired border and title. Wider or taller images are center cropped. Leave the argument out for the built-in cards. This changes the illustration only. The accessible title, text and destination still come from the reading.

## Playback

The bundled 19-second H.264 film includes the common garden, W back, music and white light. The opening is blank under the mask. The Xcode synchronized Written group includes the three resources automatically. The assets add about 10 MB to the app bundle, including configurations with the internal UI disabled.

Frames 1–360 are shared. For the last 96 frames, the Core Image handler reads the movie timestamp at 24 fps and uses the corresponding tile from GardenAperture.png and rectangle from GardenPlacement.json. The atlas is twelve columns by eight rows, starting at the upper left. Black preserves the movie and white shows the illustration. The position data uses top-left coordinates in the original 1080 × 1920 frame. The movie is 720 × 1280. A single player keeps the light, image and sound together.

Run `bash tools/pack_garden_reveal.sh "/path/to/Moon Garden VI/Media"` only to replace the animation itself. Use the original three separate tracks and the WAV. A finished example MP4 already contains a face and is unsuitable here.

## Install on a development iPhone

On a Mac with Xcode signed in to the Written team, connect one unlocked, trusted iPhone over USB. Complete any pairing or Developer Mode prompts in Xcode. From this checkout, run `bash tools/install_garden_iphone.sh`. If multiple devices are attached, pass the chosen iPhone identifier from Xcode’s Devices and Simulators window as the only argument. Keep identifiers local.

This signs a Debug build with `WRITTEN_INTERNAL_RECALL` and lets Xcode update its development profiles. It uses Written’s normal bundle ID and can replace an installed copy. It never uninstalls the app or resets its data. The script checks the bundle ID, signature and three animation resources before installing. It then opens Written. Use **Grow** and the completed flower to reveal the signed-in account’s reading. Existing account and import requirements still apply.

## Checks

Run `python3 tools/test_garden_install.py` for the simulated device checks and `python3 tools/test_garden_film.py` with FFmpeg and ffprobe installed. On a Mac with Xcode, run `bash tools/check_garden_ios.sh` for the identity fixtures and unsigned internal simulator build.

Check a normal reveal, Skip and Reduce Motion. Interrupt playback, resume and background it. Sign out before the next draw. Verify the next account gets its own reading. For a custom picture, compare the final frame with the settled image. Check that opening starts between the sides of the W, shows the middle first and clears both ends by 17 seconds.
