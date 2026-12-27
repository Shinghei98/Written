"""Inspect the Xcode Debug product, including its debug dylib, before a phone run."""
import hashlib
import json
import plistlib
from pathlib import Path
import re
import sys


def check(app: Path) -> None:
    info = plistlib.loads((app / "Info.plist").read_bytes())
    if info.get("CFBundleIdentifier") != "com.written.datingapp.staging":
        raise ValueError("expected Written Staging")
    if any(key in info for key in ("CFBundleURLTypes", "UIBackgroundModes", "NSAppTransportSecurity")
           ) or any(key.endswith("UsageDescription") for key in info):
        raise ValueError("unexpected URL, transport, background or permission configuration")
    if (info.get("LSApplicationQueriesSchemes") != ["instagram-stories"]
            or not re.fullmatch(r"[0-9]+", str(info.get("FacebookAppID", "")))):
        raise ValueError("expected only the Stories editor as a staging URL query")
    if (app / "PlugIns").exists():
        raise ValueError("unexpected extension")
    required = ["Assets.car", "Quicksand-Regular.ttf", "Quicksand-OFL.txt", "GardenAperture.png",
                "GardenPlacement.json", "GardenFilm.mp4", "SaplingArtPaths.bin", "RoseGlazes.jpg",
                "SaplingWash.png", "checkerboard.jpg", "memory-sections.json", "origin-art.json"]
    for name in required:
        if not (app / name).is_file() or not (app / name).stat().st_size:
            raise ValueError("missing resource " + name)
    if hashlib.sha256((app / "checkerboard.jpg").read_bytes()).hexdigest() != (
            "7bb77ad144656e3029a2b4123cf99c19d06562c6112b25cd8b02076a766a6b58"):
        raise ValueError("unexpected staging photo")
    # Raw PNG stored as .bin so Xcode cannot rewrite the verified bytes.
    receipt = Path(__file__).resolve().parents[1] / "aws/campus/joint/verified.json"
    corgi = json.loads(receipt.read_text())["artwork"]["pet"]
    if hashlib.sha256((app / "sample-corgi.bin").read_bytes()).hexdigest() != corgi["sha256"]:
        raise ValueError("unexpected staging corgi")
    binary = (app / info["CFBundleExecutable"]).read_bytes()
    for path in app.glob("*.debug.dylib"):
        binary += path.read_bytes()
    hosts = set(re.findall(rb"[a-z0-9]{20}\.supabase\.co", binary))
    if hosts != {b"cijwovvfnudkphjhlvxs.supabase.co"}:
        raise ValueError("unexpected Supabase hosts")
    for word in (b"SupabaseAuth", b"AccountScope", b"StickerPayment", b"StripePaymentSheet",
                 b"PostgREST", b"photoLibraryUsageDescription", b"sb_secret_", b"registerForRemoteNotifications",
                 b"set_grow_notification", b"sticker_share_checkout", b"sticker-checkout"):
        if word in binary:
            raise ValueError("unexpected account, payment or production services")
    for word in (b"StagingDeviceChecks", b"StagingAnchorPreview", b"PersonalitySwipeView",
                 b"GardenStickerExport", b"GrowNotifications",
                 b"com.instagram.sharedSticker.backgroundImage", b"StagingGarden", b"RoseGarden", b"GardenFilm", b"ToonNotebook", b"ClaimCards",
                 b"StagingMemories", b"personality_story_status", b"personality_claim_evidence",
                 b"edit_personality_claim", b"memory_hometown", b"pet_sticker"):
        if word not in binary:
            raise ValueError("missing staging feature " + word.decode())


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("Pass the path to the built WrittenStaging.app")
    check(Path(sys.argv[1]))
    print("Staging Debug bundle passed identifier, resource, host and shared component checks.")
