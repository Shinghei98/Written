import SwiftUI

/// Asks, in the app's own voice, before iOS asks in its own.
///
/// **iOS allows the question once, ever.** A refusal can only be undone in
/// Settings, which nobody visits — so a system dialog shown cold spends the only
/// attempt this app will ever have, and one distracted tap on "Don't Allow" ends
/// notifications permanently for that account.
///
/// So this comes first and the system dialog is shown only to somebody who has
/// already said yes here. A "not now" costs nothing: nothing is spent, and the
/// question can be put again on another day.
struct NotificationPrimer: View {
    let forGrow: Bool
    var onVisibilityChange: (Bool) -> Void = { _ in }
    var canOffer: (String) -> Bool = { _ in true }
    @Environment(\.scenePhase) private var scenePhase
    @ObservedObject private var auth = SupabaseAuth.shared
    @State private var offeredTo: String?
    @State private var answeredBy: String?

    var body: some View {
        ZStack {
            if let owner = offeredTo, owner == auth.userID {
                sheet(owner: owner)
                    .onAppear { onVisibilityChange(true) }
                    .onDisappear { onVisibilityChange(false) }
            } else {
                Color.clear.allowsHitTesting(false)
            }
        }
        .task(id: scenePhase == .active ? auth.userID : nil) {
            guard scenePhase == .active, !ReviewerSignIn.isActive,
                  let owner = auth.userID, owner == AccountScope.current, answeredBy != owner,
                  !forGrow || !PushService.growth.isEnabled(for: owner), canOffer(owner),
                  await PushService.shared.shouldPrime(forGrow: forGrow) else { return }
            // Let the Explore/Chat transition finish. Leaving the tab or
            // opening a picker unmounts this view and cancels the offer.
            if !forGrow {
                do { try await Task.sleep(for: .milliseconds(900)) } catch { return }
            }
            guard !Task.isCancelled, auth.userID == owner, answeredBy != owner,
                  !forGrow || !PushService.growth.isEnabled(for: owner) else { return }
            offeredTo = owner
        }
    }

    private func dismiss() {
        answeredBy = offeredTo
        offeredTo = nil
        Task { await PushService.shared.declinePrimer() }
    }

    private func allow(_ owner: String) {
        answeredBy = owner
        offeredTo = nil
        Task {
            await PushService.shared.askIfNeeded()
            guard await PushService.shared.isAllowed(), owner == auth.userID,
                  owner == AccountScope.current, canOffer(owner) else { return }
            PushService.growth.enable(for: owner)
        }
    }

    private func sheet(owner: String) -> some View {
        BiographicsSheet(
            title: forGrow ? "Want to know when it’s ready?" : "Stay in the loop",
            subtitle: "You can change notifications in iPhone Settings.",
            dim: 0.42,
            confirmTitle: "Turn on",
            onConfirm: { allow(owner) },
            onCancel: dismiss
        ) {
            VStack(alignment: .leading, spacing: 14) {
                line("leaf.fill", "When a Grow step finishes while you’re away")
                line("heart.fill", "New likes and matches")
                line("envelope.fill", "New messages")
                Button("Not now", action: dismiss)
                    .font(BrandFont.body(15))
                    .foregroundStyle(GardenPalette.softInk)
                    .frame(maxWidth: .infinity, minHeight: 44)
            }
            .frame(maxWidth: .infinity, alignment: .leading)
        }
    }

    /// The glyph carries the meaning and the gold carries the tone — the same
    /// gold the garden's badges, the unread count and "Say something" use, so
    /// this reads as the app's own colour for *there is something here for you*
    /// rather than as an alert.
    private func line(_ symbol: String, _ text: String) -> some View {
        HStack(spacing: 12) {
            Image(systemName: symbol)
                .font(.system(size: 14))
                .foregroundStyle(GardenPalette.badgeGold)
                // Fixed, so three glyphs of different widths leave their labels
                // on one left edge.
                .frame(width: 22, alignment: .center)
            Text(text)
                .font(BrandFont.body(15))
                .foregroundStyle(GardenPalette.ink)
        }
    }
}
