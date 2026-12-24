# Written — current state

Updated 2026-12-25 · Branch `codex/pet-portrait-import` · Written 1.0.2 build 86, Favourite feedback release.

## Build and release

The [Xcode project](Written.xcodeproj/project.pbxproj) is at **1.0.2 (86)**.
The Favourite release follows build 85 (`912f996`). The
[internal pilot](semantic/docs/INTERNAL_RECALL_TESTFLIGHT.md) uses
`WRITTEN_INTERNAL_RECALL`. Keep that flag off for public builds.

Build 85 includes [migrations](supabase/migrations) through **0535**.
The latest four add Memory term identity, Favourite responses, sticker checkout
and story progress. [Migration 0536](supabase/migrations/0536_favourite_claim_feedback.sql)
is deployed to the pilot. The worker loaded the Favourite update with an empty queue.
Apple accepted [build 86 for internal TestFlight](https://appstoreconnect.apple.com/apps/6795311162/testflight/ios) from commit `0ee76d6` and started processing it. The signed app includes the Favourite label in Memories.

## Favourite feedback

A Favourite is one Yes with strong agreement on that exact claim. Memories shows
it on the answered question and any directly matched claim. The learning export
preserves the flag on the eligible swipe. A future investigation can read the
owner's current confirmations separately from numbered source observations.
Blind replays omit this context.

## Verification

The [Favourite contract](tools/test_favourite_claim_flow.py) exercised the deployed
swipe and Memories endpoints with a rolled-back fictional account. It checked
retries, hiding, edits, study labels and the next global request without a model call.
The Swift claim checks and all 193 Python release tests passed, including the two Favourite contract tests.
