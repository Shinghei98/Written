#!/bin/bash
# Exercise the app's wallet and shipping types against macOS PassKit. No
# merchant session, payment sheet, user contacts or network access required.
set -euo pipefail
cd "$(dirname "$0")/.."
scratch=$(mktemp -d "${TMPDIR:-/tmp}/written-sticker-wallet.XXXXXXXX")
trap 'rm -rf "$scratch"' EXIT
export CLANG_MODULE_CACHE_PATH="${CLANG_MODULE_CACHE_PATH:-$scratch/modules}"
source_file=Written/Views/GardenStickerCheckout.swift

cat >"$scratch/main.swift" <<'SWIFT'
import Foundation
import Contacts
import PassKit

// Replace only the Stripe SDK factory. Keep Apple's real request, contact
// and summary item types, and use the exact checkout types from the app.
private enum StripeAPI {
    static func paymentRequest(withMerchantIdentifier merchant: String,
                               country: String, currency: String) -> PKPaymentRequest {
        let request = PKPaymentRequest()
        request.merchantIdentifier = merchant
        request.countryCode = country
        request.currencyCode = currency
        return request
    }
}
SWIFT
sed -n -e '/^enum StickerFulfillment:/,/^}/p' \
       -e '/^fileprivate struct StickerShipping:/,/^}/p' \
       -e '/^private struct StickerOrderRequest:/,/^}/p' \
       -e '/^private struct StickerQuote:/,/^}/p' "$source_file" >>"$scratch/main.swift"
cat >>"$scratch/main.swift" <<'SWIFT'

private func checkWallet() throws {
    let quote = try JSONDecoder().decode(StickerQuote.self, from: Data(#"""
        {"id":"pi_fixture","status":"requires_payment_method","amount":349,
         "currency":"usd","publishableKey":"pk_test_fixture"}
        """#.utf8))
    for method in [StickerFulfillment.pickup, .mail] {
        let request = quote.walletRequest(for: method)
        precondition(request.merchantIdentifier == "merchant.com.written.datingapp")
        precondition(request.countryCode == "US" && request.currencyCode == "USD")
        precondition(request.requiredBillingContactFields.isEmpty)
        let lines = request.paymentSummaryItems
        precondition(lines.count == 2 && lines[0].label.contains(method.label) && lines[1].label == "Written")
        precondition(lines.allSatisfy { $0.amount == NSDecimalNumber(string: "3.49") })
        if method == .mail {
            precondition(request.shippingType == .shipping)
            precondition(request.requiredShippingContactFields == [.name, .postalAddress])
        } else {
            precondition(request.requiredShippingContactFields.isEmpty)
        }
    }

    let contact = PKContact()
    precondition((try? StickerShipping(contact: nil)) == nil)
    precondition((try? StickerShipping(contact: contact)) == nil)
    var name = PersonNameComponents()
    name.givenName = "Sample"
    contact.name = name
    let address = CNMutablePostalAddress()
    address.isoCountryCode = "US"
    address.street = " 1 Test Lane \n Suite 2 "
    address.city = "Example"
    address.state = "MO"
    contact.postalAddress = address
    let incomplete = try StickerShipping(contact: contact)
    precondition(!incomplete.isComplete)
    address.postalCode = "63130"
    contact.postalAddress = address
    let shipping = try StickerShipping(contact: contact)
    precondition(shipping.isComplete && shipping.line1 == "1 Test Lane" && shipping.line2 == "Suite 2")
    var payload = StickerOrderRequest(order: "order-fixture", pack: "pack-fixture", fulfillment: .pickup)
    func body() throws -> [String: Any] {
        try JSONSerialization.jsonObject(with: JSONEncoder().encode(payload)) as! [String: Any]
    }
    let pickup = try body()
    precondition(pickup["shipping"] == nil && pickup["fulfillment"] as? String == "pickup")
    payload = StickerOrderRequest(order: "order-fixture", pack: "pack-fixture", fulfillment: .mail, shipping: shipping)
    let mail = try body()
    precondition((mail["shipping"] as? [String: String])?["postal_code"] == "63130")
    print("PASS PassKit pickup and mail, USD 3.49 totals, required contacts and address encoding")
}

try checkWallet()
SWIFT
swiftc "$scratch/main.swift" -o "$scratch/check"
"$scratch/check"
