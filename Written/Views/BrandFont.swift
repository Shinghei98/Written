import CoreText
import SwiftUI

/// Quicksand Regular — the face the logo tagline is set in. The file lives at
/// `Resources/Fonts/Quicksand-Regular.ttf`, with its OFL license beside it as
/// the font's terms require. This is the only place headline type is chosen.
///
/// The static Regular is deliberate: Google's variable `Quicksand[wght].ttf`
/// defaults to Light 300, which is too thin next to the logo.
enum BrandFont {
    private static let name = "Quicksand-Regular"

    /// This project's Info.plist is generated from build settings, and Xcode
    /// does not carry a `UIAppFonts` key through, so the bundled face has to be
    /// registered by hand at launch instead. Must run before the first view
    /// renders, or `Font.custom` silently falls back to the system font.
    static func register() {
        guard let url = Bundle.main.url(forResource: name, withExtension: "ttf") else {
            assertionFailure("Quicksand-Regular.ttf is missing from the bundle")
            return
        }
        var error: Unmanaged<CFError>?
        if !CTFontManagerRegisterFontsForURL(url as CFURL, .process, &error) {
            assertionFailure("Could not register \(name): \(String(describing: error?.takeRetainedValue()))")
        }
    }

    static func title(_ size: CGFloat) -> Font {
        .custom(name, size: size, relativeTo: .largeTitle)
    }

    /// The same face at body sizes, for screens that should be entirely in it
    /// rather than Quicksand headings over a system-font page.
    static func body(_ size: CGFloat) -> Font {
        .custom(name, size: size, relativeTo: .body)
    }
}
