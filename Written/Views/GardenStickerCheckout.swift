#if WRITTEN_INTERNAL_RECALL && !WRITTEN_CAMPUS_PROFILE
import Contacts
import PassKit
import StripeApplePay
import SwiftUI

enum StickerFulfillment: String, CaseIterable, Codable {
    case mail, pickup

    var label: String {
        switch self {
        case .pickup: "Pick up at WashU"
        case .mail: "Mail it to me"
        }
    }
}

struct GardenStickerCheckout: View {
    let draw: GardenDraw
    @ObservedObject var checkout: StickerPayment
    let openStory: () async -> Bool
    static let priceInCents = 349
    static let price = (Decimal(priceInCents) / 100).formatted(.currency(code: "USD"))
    static let freePrice = Decimal.zero.formatted(.currency(code: "USD"))

    @Environment(\.dismiss) private var dismiss
    @Environment(\.dynamicTypeSize) private var typeSize
    @State private var requestedFulfillment: StickerFulfillment?
    @State private var openingStory = false
    @State private var enteringAddress = false

    private var isBusy: Bool { openingStory || requestedFulfillment != nil || checkout.isPaying || checkout.isPreparing }

    var body: some View {
        ViewThatFits(in: .vertical) {
            contents
            ScrollView { contents }
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
        .foregroundStyle(GardenPalette.ink)
        .background(GardenPalette.parchment.ignoresSafeArea())
        .presentationDetents(typeSize.isAccessibilitySize ? [.large] : [.height(610), .large])
        .presentationDragIndicator(.visible)
        .interactiveDismissDisabled(isBusy)
        .preferredColorScheme(.light)
        .sheet(isPresented: $enteringAddress) {
            StickerMailForm(checkout: checkout)
        }
        .task(id: requestedFulfillment) {
            guard let requestedFulfillment else { return }
            await checkout.buy(draw: draw, fulfillment: requestedFulfillment)
            self.requestedFulfillment = nil
        }
        .alert("Sticker checkout", isPresented: Binding(
            get: { checkout.message != nil && !enteringAddress },
            set: { if !$0 { checkout.message = nil } }
        )) {
            Button("OK", role: .cancel) {}
        } message: {
            Text(checkout.message ?? "")
        }
    }

    private var contents: some View {
        VStack(alignment: .leading, spacing: 14) {
            HStack {
                Text("Your sticker pack")
                    .font(BrandFont.title(27))
                    .accessibilityAddTraits(.isHeader)
                Spacer()
                Button { dismiss() } label: {
                    Image(systemName: "xmark").font(.body.weight(.medium))
                        .frame(width: 44, height: 44)
                }
                .buttonStyle(.plain)
                .disabled(isBusy)
                .accessibilityLabel("Close checkout")
            }
            Picker("How would you like your stickers?", selection: $checkout.fulfillment) {
                ForEach(StickerFulfillment.allCases, id: \.self) { option in
                    Text(option.label).tag(option)
                }
            }
            .pickerStyle(.segmented)
            .disabled(isBusy || checkout.orderComplete)

            VStack(alignment: .leading, spacing: 8) {
                preview
                if checkout.fulfillment == .pickup {
                    Text("Danforth University Center (DUC)")
                        .font(.subheadline.weight(.semibold))
                    Text("6475 Forsyth Blvd, St. Louis, MO")
                        .font(.footnote).foregroundStyle(GardenPalette.softInk)
                } else {
                    Text(checkout.hasShareDiscount ? "We'll mail your pack to the address you provide." :
                         "Choose your mailing address in Apple Pay.")
                        .font(.subheadline).foregroundStyle(GardenPalette.softInk)
                }
            }

            VStack(spacing: 6) {
                cartLine("Sticker pack", Self.price)
                if checkout.hasShareDiscount {
                    cartLine("Share discount", "−" + Self.price)
                        .accessibilityIdentifier("stickers.share.discount")
                }
                Divider()
                StickerPackTotal(hasShareDiscount: checkout.hasShareDiscount)
                    .font(BrandFont.body(17))
                    .fontWeight(.semibold)
            }
            if !checkout.hasShareDiscount { shareOffer }
            paymentAction
        }
        .padding(.horizontal, 22).padding(.top, 22).padding(.bottom, 14)
        .frame(maxWidth: 460)
        .frame(maxWidth: .infinity)
    }

    private func cartLine(_ label: String, _ amount: String) -> some View {
        HStack {
            Text(label)
            Spacer()
            Text(amount).monospacedDigit()
        }
        .font(BrandFont.body(17))
        .accessibilityElement(children: .combine)
    }

    private var shareOffer: some View {
        StickerShareOffer(openingStory: openingStory) {
            guard !isBusy else { return }
            openingStory = true
            Task {
                defer { openingStory = false }
                if !(await openStory()) { checkout.message = "Instagram Stories couldn’t open. Check that Instagram is installed and try again." }
            }
        }
        .disabled(isBusy)
    }

    private var preview: some View {
        Color.clear
            .aspectRatio(2.12, contentMode: .fit)
            .overlay {
                Image(checkout.fulfillment == .mail ? "StickerPackMail" : "StickerPickupDUC")
                    .resizable().scaledToFill().accessibilityHidden(true)
            }
            .clipShape(RoundedRectangle(cornerRadius: 14))
            .overlay(alignment: .bottomTrailing) {
                if checkout.fulfillment == .pickup {
                    Link("© OpenStreetMap contributors", destination: URL(string: "https://www.openstreetmap.org/copyright")!)
                        .font(.caption2)
                        .foregroundStyle(GardenPalette.softInk)
                        .padding(.horizontal, 5).background(GardenPalette.card, in: Capsule())
                        .padding(6)
                }
            }
    }

    private var paymentAction: some View {
        Group {
            if checkout.orderComplete {
                Label(checkout.receiptLabel, systemImage: "checkmark.circle.fill")
                    .font(.body.weight(.semibold))
                    .accessibilityIdentifier("stickers.checkout.success")
            } else if checkout.isPreparing {
                ProgressView("Preparing…").font(.footnote)
            } else if checkout.hasShareDiscount {
                Button(checkout.fulfillment == .mail ? "Continue to mailing address" : "Place free order") {
                    if checkout.fulfillment == .mail {
                        enteringAddress = true
                    } else {
                        Task { await checkout.placeFreeOrder(fulfillment: .pickup) }
                    }
                }
                .buttonStyle(PressShrinkButtonStyle(fill: GardenPalette.ink, foreground: GardenPalette.card))
                .disabled(isBusy)
                .accessibilityIdentifier("stickers.placeFree")
            } else {
                PayWithApplePayButton(.buy) { requestedFulfillment = checkout.fulfillment }
                    .payWithApplePayButtonStyle(.black)
                    .disabled(isBusy)
                    .accessibilityIdentifier("stickers.applepay")
            }
        }
        .frame(maxWidth: .infinity).frame(height: 50)
    }
}

private struct StickerPackTotal: View {
    let hasShareDiscount: Bool

    var body: some View {
        HStack(alignment: .firstTextBaseline, spacing: 8) {
            Text("Total")
            Spacer(minLength: 8)
            if hasShareDiscount {
                Text(GardenStickerCheckout.price)
                    .fontWeight(.regular)
                    .strikethrough()
                    .foregroundStyle(.secondary)
                    .accessibilityLabel("Originally \(GardenStickerCheckout.price)")
            }
            Text(hasShareDiscount ? GardenStickerCheckout.freePrice : GardenStickerCheckout.price)
                .fontWeight(.semibold)
        }
        .monospacedDigit()
        .accessibilityElement(children: .combine)
        .accessibilityIdentifier("stickers.total")
    }
}

private struct StickerMailForm: View {
    @ObservedObject var checkout: StickerPayment
    @Environment(\.dismiss) private var dismiss
    @State private var address = StickerShipping()
    private static let countries = Locale.Region.isoRegions.map(\.identifier)
        .map { (code: $0, name: Locale.current.localizedString(forRegionCode: $0) ?? $0) }
        .sorted { $0.name.localizedStandardCompare($1.name) == .orderedAscending }

    var body: some View {
        NavigationStack {
            Form {
                Section("Mailing address") {
                    TextField("Full name", text: $address.name).textContentType(.name)
                    TextField("Street address", text: $address.line1).textContentType(.streetAddressLine1)
                    TextField("Apartment or suite (optional)", text: $address.line2).textContentType(.streetAddressLine2)
                    TextField("City", text: $address.city).textContentType(.addressCity)
                    TextField("State, province or region", text: $address.state).textContentType(.addressState)
                    TextField("Postal code", text: $address.postal_code).textContentType(.postalCode)
                    Picker("Country or region", selection: $address.country) {
                        ForEach(Self.countries, id: \.code) { entry in Text(entry.name).tag(entry.code) }
                    }
                }
                .privacySensitive()
                Section {
                    StickerPackTotal(hasShareDiscount: checkout.hasShareDiscount)
                    Button("Place free order") {
                        Task {
                            await checkout.placeFreeOrder(fulfillment: .mail, shipping: address)
                            if checkout.orderComplete { dismiss() }
                        }
                    }
                    .disabled(!address.isComplete || checkout.isPreparing)
                    .accessibilityIdentifier("stickers.mail.place")
                    if let message = checkout.message { Text(message).font(.footnote) }
                }
            }
            .disabled(checkout.isPreparing)
            .navigationTitle("Mail your sticker pack")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button("Cancel") { dismiss() }.disabled(checkout.isPreparing)
                }
            }
        }
        .presentationDetents([.large])
        .interactiveDismissDisabled(checkout.isPreparing)
        .onDisappear { checkout.message = nil }
    }
}

fileprivate struct StickerShipping: Encodable {
    var name = ""
    var line1 = ""
    var line2 = ""
    var city = ""
    var state = ""
    var postal_code = ""
    var country = Locale.current.region?.identifier ?? "US"

    init() {}

    var fields: [String: String] {
        ["name": name, "line1": line1, "line2": line2, "city": city, "state": state,
         "postal_code": postal_code, "country": country.uppercased()]
            .mapValues { $0.trimmingCharacters(in: .whitespacesAndNewlines) }.filter { !$0.value.isEmpty }
    }

    var isComplete: Bool {
        let fields = self.fields
        let required = ["name","line1","country"] + (["US","CA"].contains(country) ? ["city","state","postal_code"] : [])
        return required.allSatisfy { fields[$0] != nil } && fields.values.allSatisfy { $0.count <= 500 }
    }

    init(contact: PKContact?) throws {
        guard let address = contact?.postalAddress, let recipient = contact?.name else {
            throw PKPaymentRequest.paymentContactInvalidError(withContactField: .postalAddress,
                                                              localizedDescription: "Choose a name and mailing address.")
        }
        let name = PersonNameComponentsFormatter.localizedString(from: recipient, style: .long)
        let lines = address.street.components(separatedBy: .newlines)
            .map { $0.trimmingCharacters(in: .whitespaces) }.filter { !$0.isEmpty }
        guard !name.isEmpty, let first = lines.first, !address.isoCountryCode.isEmpty else {
            throw PKPaymentRequest.paymentContactInvalidError(withContactField: .postalAddress,
                                                              localizedDescription: "Choose a complete mailing address.")
        }
        self.name = name
        line1 = first
        line2 = lines.dropFirst().joined(separator: "\n")
        city = address.city
        state = address.state
        postal_code = address.postalCode
        country = address.isoCountryCode
    }
}

private struct StickerOrderRequest: Encodable {
    var action = "prepare"
    let order: String
    let pack: String
    let fulfillment: StickerFulfillment
    var initialFulfillment: StickerFulfillment?
    var intent: String?
    var paymentMethod: String?
    var shipping: StickerShipping?
}

private struct StickerQuote: Decodable {
    let id: String
    let status: String
    let amount: Int
    let currency: String
    let publishableKey: String
    let clientSecret: String?
    let fulfillment: StickerFulfillment?

    func walletRequest(for fulfillment: StickerFulfillment) -> PKPaymentRequest {
        let request = StripeAPI.paymentRequest(withMerchantIdentifier: "merchant.com.written.datingapp",
                                               country: "US", currency: currency.uppercased())
        request.requiredBillingContactFields = []
        if fulfillment == .mail {
            request.shippingType = .shipping
            request.requiredShippingContactFields = [.name, .postalAddress]
        }
        let total = NSDecimalNumber(decimal: Decimal(amount) / 100)
        request.paymentSummaryItems = [
            PKPaymentSummaryItem(label: "Sticker pack · " + fulfillment.label, amount: total),
            PKPaymentSummaryItem(label: "Written", amount: total)
        ]
        return request
    }
}

@MainActor
final class StickerPayment: NSObject, ObservableObject, ApplePayContextDelegate {
    @Published var fulfillment = StickerFulfillment.mail
    @Published private(set) var isPreparing = false
    @Published private(set) var succeeded = false
    @Published private(set) var receiptLabel = "Test payment complete"
    @Published private(set) var isPaying = false
    @Published var message: String?
    @Published private(set) var hasShareDiscount: Bool
    @Published private var freeFulfillment: StickerFulfillment?
    var orderComplete: Bool { hasShareDiscount ? freeFulfillment != nil : succeeded }
    private let draw: GardenDraw
    private let shareKey: String
    private var needsOpenSync: Bool { UserDefaults.standard.bool(forKey: shareKey + ".pending") }
    private var context: STPApplePayContext?
    private var pending: StickerOrderRequest?
    private var owner: String?

    init(draw: GardenDraw) {
        self.draw = draw
        shareKey = "written.stickerShare.\(draw.owner).\(draw.importID.uuidString)"
        let saved = UserDefaults.standard.string(forKey: shareKey + ".receipt").flatMap(StickerFulfillment.init(rawValue:))
        freeFulfillment = saved
        hasShareDiscount = saved != nil || UserDefaults.standard.bool(forKey: shareKey)
        super.init()
        if let saved { complete(saved) }
    }

    func storyOpened() {
        guard AccountScope.current == draw.owner, !hasShareDiscount else { return }
        // iOS may suspend Written as soon as Instagram opens. Persist the event before any network call.
        UserDefaults.standard.set(true, forKey: shareKey + ".pending")
        UserDefaults.standard.set(true, forKey: shareKey)
        hasShareDiscount = true
        Task { await restoreShareCart() }
    }

    func restoreShareCart() async {
        do { try await shareCart(needsOpenSync ? "opened" : "status") }
        catch { /* The cached discount stays usable. Placing the order retries the handoff. */ }
    }

    private func shareCart(_ action: String, method: StickerFulfillment? = nil, shipping: StickerShipping? = nil) async throws {
        guard SupabaseAuth.shared.userID == draw.owner else { throw URLError(.userAuthenticationRequired) }
        var body: [String: Any] = ["p_pack": draw.importID.uuidString, "p_action": action]
        if let method { body["p_fulfillment"] = method.rawValue }
        if let shipping { body["p_shipping"] = shipping.fields }
        let rows = try await PostgREST.callFunction("sticker_share_checkout", arguments: body)
        guard SupabaseAuth.shared.userID == draw.owner,
              let cart = rows.first, let status = cart["status"] as? String,
              cart["subtotal_cents"] as? Int == GardenStickerCheckout.priceInCents else { throw URLError(.badServerResponse) }
        if status == "full_price", action == "status" { return }
        guard ["discounted","ordered"].contains(status),
              cart["discount_cents"] as? Int == GardenStickerCheckout.priceInCents,
              cart["total_cents"] as? Int == 0, action != "place" || status == "ordered" else {
            throw URLError(.badServerResponse)
        }
        hasShareDiscount = true
        UserDefaults.standard.set(true, forKey: shareKey)
        UserDefaults.standard.removeObject(forKey: shareKey + ".pending")
        if status == "ordered" {
            guard let id = cart["order_id"] as? String, UUID(uuidString: id) != nil,
                  let method = (cart["fulfillment"] as? String).flatMap(StickerFulfillment.init(rawValue:))
            else { throw URLError(.badServerResponse) }
            UserDefaults.standard.set(method.rawValue, forKey: shareKey + ".receipt")
            freeFulfillment = method
            complete(method)
        }
    }

    fileprivate func placeFreeOrder(fulfillment: StickerFulfillment, shipping: StickerShipping? = nil) async {
        guard hasShareDiscount, freeFulfillment == nil, !isPreparing, !isPaying else { return }
        isPreparing = true
        defer { isPreparing = false }
        message = nil
        do {
            if needsOpenSync { try await shareCart("opened") }
            try await shareCart("place", method: fulfillment, shipping: shipping)
        } catch {
            message = "Couldn’t confirm your free order. Your discount is saved. Please try again."
        }
    }

    private enum CheckoutError: Error { case shareDiscountAvailable }

    private func submit(_ payload: StickerOrderRequest, owner: String) async throws -> StickerQuote {
        guard let token = await SupabaseAuth.shared.validAccessToken(),
              SupabaseAuth.shared.userID == owner else { throw URLError(.userAuthenticationRequired) }
        var request = URLRequest(url: AppConfig.supabaseURL.appendingPathComponent("functions/v1/sticker-checkout"))
        request.httpMethod = "POST"
        request.setValue(AppConfig.supabaseAnonKey, forHTTPHeaderField: "apikey")
        request.setValue("Bearer \(token)", forHTTPHeaderField: "Authorization")
        request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        request.httpBody = try JSONEncoder().encode(payload)
        let (data, response) = try await URLSession.shared.data(for: request)
        guard SupabaseAuth.shared.userID == owner else { throw URLError(.userAuthenticationRequired) }
        if (response as? HTTPURLResponse)?.statusCode == 409,
           (try? JSONDecoder().decode([String: String].self, from: data))?["error"] == "share_discount_available" {
            throw CheckoutError.shareDiscountAvailable
        }
        guard (response as? HTTPURLResponse)?.statusCode == 200 else {
            throw URLError(.badServerResponse)
        }
        let result = try JSONDecoder().decode(StickerQuote.self, from: data)
        guard result.publishableKey.hasPrefix("pk_test_"), result.currency == "usd" else {
            throw URLError(.badServerResponse)
        }
        return result
    }

    func buy(draw: GardenDraw, fulfillment: StickerFulfillment) async {
        guard !isPreparing, !isPaying, !succeeded, !hasShareDiscount else { return }
        isPreparing = true
        defer { isPreparing = false }
        message = nil
        pending = nil
        owner = draw.owner
        let defaults = UserDefaults.standard
        let prefix = "written.testStickerOrder.\(draw.owner).\(draw.importID.uuidString)"
        do {
            // Replace an expired, differently priced or differently fulfilled unpaid order once.
            for _ in 0..<2 {
                let order = defaults.string(forKey: prefix) ?? UUID().uuidString
                let originalChoice = defaults.string(forKey: prefix + ".fulfillment")
                    .flatMap(StickerFulfillment.init(rawValue:)) ?? fulfillment
                defaults.set(order, forKey: prefix)
                defaults.set(originalChoice.rawValue, forKey: prefix + ".fulfillment")
                var payload = StickerOrderRequest(order: order, pack: draw.importID.uuidString, fulfillment: fulfillment,
                                                  initialFulfillment: originalChoice,
                                                  intent: defaults.string(forKey: prefix + ".intent"))
                let result = try await submit(payload, owner: draw.owner)
                defaults.set(result.id, forKey: prefix + ".intent")
                try Task.checkCancellation()
                switch result.status {
                case "succeeded":
                    complete(result.fulfillment)
                    return
                case "processing", "requires_capture":
                    message = "Your test payment is processing. Check again shortly."
                    return
                case "canceled":
                    for key in [prefix, prefix + ".intent", prefix + ".fulfillment"] { defaults.removeObject(forKey: key) }
                default:
                    guard result.amount == GardenStickerCheckout.priceInCents else { throw URLError(.badServerResponse) }
                    guard !hasShareDiscount else { return }
                    payload.intent = result.id
                    pending = payload
                    presentWallet(for: result, fulfillment: fulfillment)
                    return
                }
            }
            throw URLError(.badServerResponse)
        } catch CheckoutError.shareDiscountAvailable {
            await restoreShareCart()
            message = "Your pack qualifies for the share discount. Return to checkout to place your free order."
        } catch let error as URLError where error.code == .userAuthenticationRequired {
            message = "Sign in to Written to try checkout."
        } catch {
            if !Task.isCancelled { message = "Couldn’t prepare the test payment. Please try again." }
        }
    }

    private func presentWallet(for quote: StickerQuote, fulfillment: StickerFulfillment) {
        guard let window = UIApplication.shared.connectedScenes.compactMap({ $0 as? UIWindowScene })
            .first(where: { $0.activationState == .foregroundActive && $0.keyWindow != nil })?.keyWindow else {
            message = "Return to Written and tap Buy with Apple Pay again."
            return
        }
        StripeAPI.defaultPublishableKey = quote.publishableKey
        guard let context = STPApplePayContext(paymentRequest: quote.walletRequest(for: fulfillment), delegate: self) else {
            message = "Apple Pay couldn’t open. Check that Wallet has a supported card."
            return
        }
        self.context = context
        isPaying = true
        context.presentApplePay(from: window)
    }

    func applePayContext(_ context: STPApplePayContext, didCreatePaymentMethod paymentMethod: StripeAPI.PaymentMethod,
                         paymentInformation: PKPayment) async throws -> String {
        guard var payload = pending, let owner else { throw URLError(.userAuthenticationRequired) }
        payload.action = "authorize"
        payload.paymentMethod = paymentMethod.id
        if payload.fulfillment == .mail { payload.shipping = try StickerShipping(contact: paymentInformation.shippingContact) }
        let paid = try await submit(payload, owner: owner)
        guard paid.id == payload.intent, let secret = paid.clientSecret else { throw URLError(.badServerResponse) }
        return secret
    }

    func applePayContext(_ context: STPApplePayContext, didCompleteWith status: STPApplePayContext.PaymentStatus, error: Error?) {
        self.context = nil
        defer { pending = nil }
        isPaying = false
        switch status {
        case .success: complete(pending?.fulfillment)
        case .userCancellation: break
        case .error: message = "The test payment didn’t complete. Try again to check its status."
        @unknown default: message = "Check your test payment status before trying again."
        }
    }

    private func complete(_ fulfillment: StickerFulfillment?) {
        if let fulfillment { self.fulfillment = fulfillment }
        switch fulfillment {
        case .pickup: receiptLabel = "Pickup confirmed"
        case .mail: receiptLabel = "Mail order confirmed"
        case nil: receiptLabel = "Test payment complete"
        }
        succeeded = true
    }
}
#endif
