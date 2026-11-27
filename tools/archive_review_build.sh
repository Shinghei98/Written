#!/bin/zsh
# Archive the Google reviewer build (REVIEW_BUILD; see Written/Services/ReviewerSignIn.swift).
#
# Needs two lines in ~/.written/env, never in the repository:
#   WRITTEN_REVIEWER_PHONE=+1XXXXXXXXXX   (E.164, the Supabase test number)
#   WRITTEN_REVIEWER_CODE=XXXXXX          (its fixed SMS_TEST_OTP)
#
# Then upload from Organizer -> Distribute App -> App Store Connect
# (NOT "TestFlight Internal Only"), add the build to the external group only,
# and never select this build for an App Store release.
set -euo pipefail
cd "$(dirname "$0")/.."
set -a; source ~/.written/env; set +a
: "${WRITTEN_REVIEWER_PHONE:?add WRITTEN_REVIEWER_PHONE to ~/.written/env}"
: "${WRITTEN_REVIEWER_CODE:?add WRITTEN_REVIEWER_CODE to ~/.written/env}"
[[ "$WRITTEN_REVIEWER_PHONE" == +* ]] || { echo "WRITTEN_REVIEWER_PHONE must be E.164 (start with +)"; exit 1; }

ARCHIVE="$HOME/Library/Developer/Xcode/Archives/$(date +%Y-%m-%d)/Written-review-$(date +%H%M).xcarchive"
xcodebuild -quiet -project Written.xcodeproj -scheme Written -configuration Release \
  -destination 'generic/platform=iOS' -archivePath "$ARCHIVE" \
  SWIFT_ACTIVE_COMPILATION_CONDITIONS=REVIEW_BUILD \
  WRITTEN_REVIEWER_PHONE="$WRITTEN_REVIEWER_PHONE" \
  WRITTEN_REVIEWER_CODE="$WRITTEN_REVIEWER_CODE" \
  archive

PLIST="$ARCHIVE/Products/Applications/Written.app/Info.plist"
for key in WrittenReviewerPhone WrittenReviewerCode; do
  v="$(/usr/libexec/PlistBuddy -c "Print :$key" "$PLIST" 2>/dev/null || true)"
  [[ -n "$v" && "$v" != '$('* ]] || { echo "archive is missing $key"; exit 1; }
done
echo "build: $(/usr/libexec/PlistBuddy -c 'Print :CFBundleVersion' "$PLIST")  sdk: $(/usr/libexec/PlistBuddy -c 'Print :DTSDKName' "$PLIST")"
echo "plugins: $(ls "$ARCHIVE/Products/Applications/Written.app/PlugIns/" | tr '\n' ' ')"
echo "reviewer account: present (values not printed)"
open -a Xcode "$ARCHIVE"
