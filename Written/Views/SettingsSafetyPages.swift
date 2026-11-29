import SwiftUI
import Contacts

/// People this user does not want seeing them.
///
/// Built on `BanList.Kind.person`, which has existed since blocking was added
/// to the chat — so a block made here and a block made from a profile are the
/// same fact, cached locally, pushed by `SyncService.pushBans`, and restored on
/// a new device. Nothing new is stored.
struct BlockListView: View {
    @ObservedObject var viewModel: DistillViewModel

    @State private var isSyncingContacts = false
    @State private var contactsDenied = false
    @State private var isAdding = false
    @State private var draft = ""
    @FocusState private var isFocused: Bool

    /// **The same country the sign-in page defaults to, and the same picker.**
    ///
    /// A block reaches the other account only if the number resolves, and
    /// `0124` compares digits and deliberately refuses to guess a region —
    /// prefixing this phone's own dial code would silently block a stranger
    /// abroad who happens to share the digits. So the country has to be
    /// *stated*, and a free-text field is the one shape that cannot state it.
    ///
    /// **This was a real failure rather than a hypothetical one.** Blocking
    /// somebody by their ten-digit national number wrote a local ban, matched
    /// no account, and reported nothing — because `block_by_phone` returns void
    /// whether or not it found anybody, which is what stops the block list
    /// becoming an oracle for *"is this person on Written?"*. That silence is
    /// correct, so the fix belongs at the input.
    @State private var country: Country = .unitedStates
    @State private var isPickingCountry = false

    var body: some View {
        SettingsSubPage(title: "Block list") {
            VStack(alignment: .leading, spacing: 0) {
                HStack(alignment: .top, spacing: 12) {
                    VStack(alignment: .leading, spacing: 4) {
                        Text("Sync contacts")
                            .font(.system(size: 16))
                            .foregroundStyle(GardenPalette.ink)
                        Text(contactsDenied
                             ? "Written cannot read your contacts. Turn it on in Settings to block people you already know."
                             : "Blocks everyone in your phone's contacts, so people you already know cannot see you.")
                            .font(.system(size: 13))
                            .foregroundStyle(GardenPalette.muted)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                    Spacer(minLength: 8)
                    Toggle("", isOn: $isSyncingContacts)
                        .labelsHidden()
                        .tint(GardenPalette.gold)
                }
                .padding(.vertical, 12)

                Rectangle().fill(GardenPalette.unreadBand).frame(height: 1)

                entries

                Button {
                    withAnimation(.easeOut(duration: 0.18)) { isAdding = true }
                } label: {
                    HStack(spacing: 8) {
                        Image(systemName: "plus")
                            .font(.system(size: 14, weight: .semibold))
                        Text("Block someone")
                            .font(.system(size: 16))
                    }
                    .foregroundStyle(GardenPalette.gold)
                    .padding(.vertical, 14)
                }
            }
            .padding(.horizontal, 20)
        }
        // **Asked on the toggle, never on appear.** This project lost a week to
        // two permission prompts colliding, and the rule that came out of it is
        // that nothing in this app raises a system alert from `onAppear` or
        // `task`. A contacts prompt fires because somebody reached for it.
        .onChange(of: isSyncingContacts) { on in
            guard on else { return }
            Task { await importContacts() }
        }
        // The same sheet the word filter and the biographics rows use, for the
        // same reason: two screens that ask the same kind of question should
        // not answer it in two different shapes.
        .overlay { addSheet }
        // **Full screen, as the sign-in page presents it.** A country list is a
        // long scroll with a search field; over a card it would be a scroll
        // inside a scroll, and the same list should not behave differently
        // depending on which screen asked for it.
        .fullScreenCover(isPresented: $isPickingCountry) {
            CountryPickerView(
                selection: $country,
                onClose: { isPickingCountry = false }
            )
        }
    }

    /// **"Block" rather than "Confirm", and that follows `ReportSheet`.** A
    /// button that names what it does is the difference between confirming an
    /// edit and shutting somebody out. No Cancel: `BiographicsSheet` dismisses
    /// on a tap outside.
    @ViewBuilder
    private var addSheet: some View {
        if isAdding {
            BiographicsSheet(
                title: "Block someone",
                // **Says what it does now.** The old line — "They won't see your
                // profile, and you won't see theirs" — promised mutual
                // invisibility that a local ban could never deliver, and only
                // became true once `0123` made the block server-side and
                // symmetric. The number is what makes it reach them, so the
                // subtitle asks for the thing the mechanism needs.
                subtitle: "Their number, with its country code. "
                        + "You won't see each other again.",
                confirmEnabled: !draft.trimmingCharacters(in: .whitespaces).isEmpty,
                confirmTitle: "Block",
                onConfirm: {
                    // **E.164, built exactly as `PhoneNumberView` builds it** —
                    // a `+`, the dial code, then the national digits. Supabase
                    // stores the number that way, `private.phone_digits` strips
                    // the punctuation from both sides, and the two then agree.
                    // A second way of assembling this string is a second way for
                    // it to disagree with the one somebody signed up with.
                    let number = country.dialCode + draft.filter(\.isNumber)
                    viewModel.block(name: number)
                    draft = ""
                    withAnimation(.easeOut(duration: 0.18)) { isAdding = false }
                    // **The half that reaches the other account**, and the
                    // reason the field asks for a number rather than a name: a
                    // phone number *is* the account identity here, since
                    // sign-up is phone-only. `0124` resolves it server-side and
                    // says nothing about whether it found anybody, so this can
                    // report no more than that the call was made.
                    //
                    // Detached, and the local ban above does not wait on it —
                    // getting away from somebody must not be conditional on a
                    // network, which is the judgement every other safety path
                    // in this app already makes.
                    Task { await BlockService.shared.block(phone: number) }
                },
                onCancel: {
                    draft = ""
                    withAnimation(.easeOut(duration: 0.18)) { isAdding = false }
                }
            ) {
                // **A dial code beside the digits, not a free-text field.** It
                // used to read "Name or phone number", which was wrong twice: a
                // *name* only ever matched the local ban on this device and
                // reached nobody, and a number without its country code matches
                // no account at all.
                HStack(spacing: 8) {
                    Button { isPickingCountry = true } label: {
                        HStack(spacing: 4) {
                            Text(country.flag)
                            Text(country.dialCode)
                                .font(BrandFont.body(17))
                                .foregroundStyle(GardenPalette.ink)
                        }
                        .padding(.vertical, 11)
                        .padding(.horizontal, 12)
                        .background(GardenPalette.parchment, in: RoundedRectangle(cornerRadius: 12))
                        .overlay {
                            RoundedRectangle(cornerRadius: 12)
                                .strokeBorder(GardenPalette.ink.opacity(0.08), lineWidth: 1)
                        }
                    }
                    .buttonStyle(.plain)
                    .accessibilityLabel("Country code, \(country.dialCode)")

                    TextField("Phone number", text: $draft)
                        .font(BrandFont.body(17))
                        .foregroundStyle(GardenPalette.ink)
                        .keyboardType(.phonePad)
                        .autocorrectionDisabled()
                        .submitLabel(.done)
                        .focused($isFocused)
                        .padding(.vertical, 11)
                        .padding(.horizontal, 14)
                        .background(GardenPalette.parchment, in: RoundedRectangle(cornerRadius: 12))
                        .overlay {
                            RoundedRectangle(cornerRadius: 12)
                                .strokeBorder(GardenPalette.ink.opacity(0.08), lineWidth: 1)
                        }
                }
            }
            .onAppear { isFocused = true }
            .transition(.opacity)
        }
    }

    @ViewBuilder
    private var entries: some View {
        let blocked = viewModel.blockedKeys.sorted()
        if blocked.isEmpty {
            Text("Nobody is blocked.")
                .font(.system(size: 14))
                .foregroundStyle(GardenPalette.muted)
                .padding(.vertical, 16)
        } else {
            ForEach(blocked, id: \.self) { key in
                HStack {
                    Text(key)
                        .font(.system(size: 16))
                        .foregroundStyle(GardenPalette.ink)
                    Spacer()
                    Button {
                        viewModel.unblock(key: key)
                        // **Both halves, or blocking is one-way.** The row is
                        // whatever was typed, so this is only meaningful when
                        // that was a number — which is exactly when a server
                        // block was written. For a name it lifts nothing and
                        // costs one silent call, and the alternative is
                        // guessing here which of the two a string was.
                        Task { await BlockService.shared.unblock(phone: key) }
                    } label: {
                        Image(systemName: "xmark")
                            .font(.system(size: 13, weight: .semibold))
                            .foregroundStyle(GardenPalette.muted)
                            .frame(width: 32, height: 32)
                    }
                    .accessibilityLabel("Unblock \(key)")
                }
                .padding(.vertical, 6)
            }
        }
    }

    /// Names only. **No phone numbers or emails leave the device** — the ban
    /// list travels to Postgres, and uploading somebody's address book would be
    /// collecting data about people who never agreed to anything. A name is
    /// what the block matches on here.
    private func importContacts() async {
        let store = CNContactStore()
        let granted = (try? await store.requestAccess(for: .contacts)) ?? false
        guard granted else {
            contactsDenied = true
            isSyncingContacts = false
            return
        }

        // **Still names only, and the phone numbers stay here.** Sending the
        // address book to `block_by_phones` would make the contacts toggle
        // reach real accounts — and it would upload identifiers for hundreds of
        // people who never agreed to anything, which is precisely what the note
        // above refuses. A number somebody *types* into the field below is one
        // they chose to submit about one person; an address book is not, and
        // the difference is consent rather than volume.
        //
        // So this half remains local, and the toggle's subtitle overstates what
        // it does — see the gap recorded in CLAUDE.md.
        let keys = [CNContactGivenNameKey, CNContactFamilyNameKey] as [CNKeyDescriptor]
        let request = CNContactFetchRequest(keysToFetch: keys)
        var names: [String] = []
        try? store.enumerateContacts(with: request) { contact, _ in
            let name = "\(contact.givenName) \(contact.familyName)"
                .trimmingCharacters(in: .whitespaces)
            if !name.isEmpty { names.append(name) }
        }
        viewModel.block(names: names)
    }
}

/// Words that keep an invitation from ever being shown.
///
/// `0018` let a like carry a note, and this is the filter on it. Matching
/// happens on read rather than at the server: the note is already down the wire
/// by the time anybody could filter it, and a client-side test needs no policy
/// change and no migration.
struct WordFilterView: View {
    @ObservedObject var viewModel: DistillViewModel

    @State private var isAdding = false
    @State private var draft = ""
    @FocusState private var isFocused: Bool

    var body: some View {
        SettingsSubPage(title: "Word filter") {
            VStack(alignment: .leading, spacing: 0) {
                let words = viewModel.filteredWords.sorted()

                if words.isEmpty {
                    Text("No words are filtered. Invitations arrive as they were written.")
                        .font(.system(size: 14))
                        .foregroundStyle(GardenPalette.muted)
                        .padding(.vertical, 16)
                } else {
                    // **Tags rather than rows, because a filtered word is not a
                    // setting with a value.** A full-width row per word implies
                    // each has properties worth the space; a list of short
                    // strings reads faster packed, and twenty of them fit on one
                    // screen instead of five.
                    FlowLayout(spacing: 8) {
                        ForEach(words, id: \.self) { word in
                            WordTag(word: word) { viewModel.unfilter(word: word) }
                        }
                    }
                    .padding(.vertical, 12)
                }

                Button {
                    withAnimation(.easeOut(duration: 0.18)) { isAdding = true }
                } label: {
                    HStack(spacing: 8) {
                        Image(systemName: "plus")
                            .font(.system(size: 14, weight: .semibold))
                        Text("Add a word")
                            .font(.system(size: 16))
                    }
                    .foregroundStyle(GardenPalette.gold)
                    .padding(.vertical, 14)
                }
            }
            .padding(.horizontal, 20)
        }
        // **`BiographicsSheet`, like every other sheet in this app.** A system
        // alert was the quick thing and the wrong one: it drew a different
        // shape, a different typeface and a different field from the sheets
        // that ask the same kind of question two screens away. This inherits
        // the dimmed backdrop, the field and the disabled-until-typed confirm
        // rather than reproducing any of them.
        .overlay { addSheet }
        .background { debugOpener }
    }
}

extension WordFilterView {
    /// **No Cancel button, and that is inherited rather than omitted.**
    /// `BiographicsSheet` dismisses on a tap outside, which every other sheet
    /// here relies on — a cancel button would be a second way to do what the
    /// backdrop already does, and this sheet asks for one word.
    @ViewBuilder
    var addSheet: some View {
        if isAdding {
            BiographicsSheet(
                title: "Add a word",
                subtitle: "Invitations whose message contains it won't be shown to you.",
                // Nothing typed is nothing to add — the same rule the
                // biographics sheets use for an empty field.
                confirmEnabled: !draft.trimmingCharacters(in: .whitespaces).isEmpty,
                confirmTitle: "Add",
                onConfirm: {
                    viewModel.filter(word: draft)
                    draft = ""
                    withAnimation(.easeOut(duration: 0.18)) { isAdding = false }
                },
                onCancel: {
                    draft = ""
                    withAnimation(.easeOut(duration: 0.18)) { isAdding = false }
                }
            ) {
                // The same field as the school, occupation and favourite
                // sheets, down to the corner radius.
                TextField("Word", text: $draft)
                    .font(BrandFont.body(17))
                    .foregroundStyle(GardenPalette.ink)
                    .multilineTextAlignment(.center)
                    // Lower-cased, unlike the biographics fields: these are
                    // matched lower-cased anyway, and capitalising the first
                    // letter of a word somebody is filtering would only make
                    // the tag disagree with what they typed.
                    .textInputAutocapitalization(.never)
                    .autocorrectionDisabled()
                    .submitLabel(.done)
                    .focused($isFocused)
                    .padding(.vertical, 11)
                    .padding(.horizontal, 14)
                    .background(GardenPalette.parchment, in: RoundedRectangle(cornerRadius: 12))
                    .overlay {
                        RoundedRectangle(cornerRadius: 12)
                            .strokeBorder(GardenPalette.ink.opacity(0.08), lineWidth: 1)
                    }
            }
            .onAppear { isFocused = true }
            .transition(.opacity)
        }
    }
}

extension WordFilterView {
    /// `-words add` → raise the Add a word sheet on appearing, since the `+`
    /// can only be tapped and `simctl` cannot tap.
    @ViewBuilder
    var debugOpener: some View {
#if DEBUG
        Color.clear.onAppear {
            guard DebugLaunch.opensAddWord, DebugLaunch.firesOnce("add-word") else { return }
            Task {
                try? await Task.sleep(nanoseconds: 900_000_000)
                withAnimation(.easeOut(duration: 0.18)) { isAdding = true }
            }
        }
#endif
    }
}

/// One filtered word, with the cross that removes it.
///
/// **Only the cross removes it, not the whole tag.** A pill that deletes itself
/// wherever you touch it is a word lost to a thumb resting on the screen, and
/// there is no undo here — the word simply stops being filtered and the next
/// invitation carrying it arrives.
private struct WordTag: View {
    let word: String
    let onRemove: () -> Void

    var body: some View {
        HStack(spacing: 5) {
            Text(word)
                .font(.system(size: 15))
                .foregroundStyle(GardenPalette.ink)
                .lineLimit(1)

            Button(action: onRemove) {
                Image(systemName: "xmark.circle.fill")
                    .font(.system(size: 15))
                    .foregroundStyle(GardenPalette.muted.opacity(0.55))
            }
            .accessibilityLabel("Stop filtering \(word)")
        }
        .padding(.leading, 12)
        .padding(.trailing, 8)
        .padding(.vertical, 8)
        .background(Capsule().fill(GardenPalette.unreadBand))
    }
}

/// Lays its subviews left to right, wrapping to the next line when the row is
/// full.
///
/// **A real `Layout` rather than an approximation**, which iOS 16 is the floor
/// for and this project's deployment target is exactly. The usual workarounds —
/// a `LazyVGrid` with adaptive columns, or measuring text and building rows by
/// hand — both get variable-width items wrong: the grid forces every cell to
/// one width, so "sex" and "cryptocurrency" would occupy the same box, and hand
/// measurement has to guess at font metrics the layout system already knows.
///
/// Sized against `proposal.replacingUnspecifiedDimensions().width`, so it wraps
/// to the width it is actually given rather than to the screen — which matters
/// because this sits inside a page with its own horizontal padding.
struct FlowLayout: Layout {
    var spacing: CGFloat = 8
    /// Rows centred in the width rather than flush left — the Memories header's
    /// app icons, which sit under a centred title.
    var centred = false

    func sizeThatFits(proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) -> CGSize {
        let rows = rows(for: subviews, width: proposal.replacingUnspecifiedDimensions().width)
        let height = rows.reduce(CGFloat.zero) { $0 + $1.height } +
            spacing * CGFloat(max(rows.count - 1, 0))
        return CGSize(width: proposal.replacingUnspecifiedDimensions().width, height: height)
    }

    func placeSubviews(
        in bounds: CGRect,
        proposal: ProposedViewSize,
        subviews: Subviews,
        cache: inout ()
    ) {
        var y = bounds.minY
        for row in rows(for: subviews, width: bounds.width) {
            var x = bounds.minX
            if centred {
                let used = row.indices.reduce(CGFloat.zero) { $0 + subviews[$1].sizeThatFits(.unspecified).width }
                    + spacing * CGFloat(max(row.indices.count - 1, 0))
                x += max(0, (bounds.width - used) / 2)
            }
            for index in row.indices {
                let size = subviews[index].sizeThatFits(.unspecified)
                subviews[index].place(
                    at: CGPoint(x: x, y: y),
                    anchor: .topLeading,
                    proposal: ProposedViewSize(size)
                )
                x += size.width + spacing
            }
            y += row.height + spacing
        }
    }

    private struct Row {
        var indices: [Int] = []
        var height: CGFloat = 0
    }

    /// Walked once and reused by both passes, so the wrap points cannot differ
    /// between measuring and placing — which is how a flow layout ends up
    /// reporting one height and drawing another.
    private func rows(for subviews: Subviews, width: CGFloat) -> [Row] {
        var rows: [Row] = []
        var current = Row()
        var x: CGFloat = 0

        for index in subviews.indices {
            let size = subviews[index].sizeThatFits(.unspecified)
            // The first item on a row is placed however wide it is: wrapping it
            // would leave an empty line above an item that still overflows.
            if !current.indices.isEmpty, x + size.width > width {
                rows.append(current)
                current = Row()
                x = 0
            }
            current.indices.append(index)
            current.height = max(current.height, size.height)
            x += size.width + spacing
        }
        if !current.indices.isEmpty { rows.append(current) }
        return rows
    }
}

/// The same banner as the preference pages, without a Save button — these
/// pages have no draft to commit. Every edit is applied as it is made, because
/// a block that needed confirming is a block somebody thinks they made.
struct SettingsSubPage<Content: View>: View {
    let title: String
    @ViewBuilder var content: () -> Content

    @Environment(\.dismiss) private var dismiss

    var body: some View {
        ZStack(alignment: .top) {
            GardenPalette.parchment.ignoresSafeArea()

            VStack(spacing: 0) {
                HStack {
                    Button { dismiss() } label: {
                        Image(systemName: "chevron.left")
                            .font(.system(size: 17, weight: .semibold))
                            .foregroundStyle(GardenPalette.muted)
                            .frame(width: 44, height: 44)
                    }
                    .accessibilityLabel("Back")

                    Spacer()

                    Text(title)
                        .font(BrandFont.title(20))
                        .foregroundStyle(GardenPalette.ink)

                    Spacer()

                    // Balances the back arrow so the title sits centred.
                    Color.clear.frame(width: 44, height: 44)
                }
                .padding(.horizontal, 12)
                .frame(height: 56)

                ScrollView { content() }
            }
        }
        .toolbar(.hidden, for: .navigationBar)
    }
}
