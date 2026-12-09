import Foundation
import libxml2

/// Reads the desktop order cards Amazon includes in its HTML response. If a
/// response needs scripts to produce a recognizable order listing, use WebKit.
struct AmazonOrderHTML {
    typealias Node = xmlNodePtr

    struct Page {
        let orderIDs: Set<String>
        let purchases: [AmazonOrderSnapshot.Purchase]
        let next: URL?
    }

    enum ReadError: Error {
        case needsRenderedPage
        case needsSignIn
    }

    private static let orderPattern = #/orderI[dD]=([0-9A-Z-]{10,})|\/order-details\/([0-9A-Z-]{10,})|\/od\/([0-9A-Z-]{10,})/#
    private static let productPattern = #/\/(?:dp|gp\/product|gp\/aw\/d)\/([A-Z0-9]{10})/#
    private static let datePattern = #/([A-Z][a-z]+\.? \d{1,2}, \d{4}|\d{1,2} [A-Z][a-z]+ \d{4})/#
    private static let dateLabel = #/(?:order placed|ordered on)[\s:–-]*/#.ignoresCase()
    private static let privateProduct = #/pharmacy|prescription|\brx\b/#.ignoresCase()
    private static let placeholderProduct = #/^(?:amazon|prime|logo|image)$/#.ignoresCase()
    private static let emptyText = #/no orders found|no orders placed|no orders for|\b0 orders\b|you (?:have not|haven.t|didn.t|did not) (?:placed|place) any orders/#.ignoresCase()
    private static let orderTotal = #/([0-9][0-9,]*)\s+orders?\s+placed\s+in/#.ignoresCase()
    private static let orderCardClasses: Set<String> = ["order-card", "order-card-container", "js-order-card"]

    static func read(_ data: Data, encoding: String?, at url: URL) throws -> Page {
        let options = HTML_PARSE_NONET.rawValue | HTML_PARSE_NOERROR.rawValue | HTML_PARSE_NOWARNING.rawValue
        let document = data.withUnsafeBytes { bytes in
            (encoding ?? "UTF-8").withCString { charset in
                htmlReadMemory(bytes.baseAddress?.assumingMemoryBound(to: CChar.self),
                               Int32(clamping: bytes.count), nil, charset, Int32(options))
            }
        }
        guard let document else { throw ReadError.needsRenderedPage }
        defer { xmlFreeDoc(document) }
        guard let xpath = xmlXPathNewContext(document) else { throw ReadError.needsRenderedPage }
        defer { xmlXPathFreeContext(xpath) }
        let reader = AmazonOrderHTML(xpath: xpath)
        return try reader.page(at: url)
    }

    private let xpath: xmlXPathContextPtr

    private func page(at url: URL) throws -> Page {
        let signIn = """
        //form[contains(@action, '/ap/signin') or contains(@action, 'validateCaptcha')]
        | //input[@type = 'password' or @id = 'captchacharacters' or @name = 'cvf_captcha_input']
        """
        guard nodes(signIn).isEmpty else { throw ReadError.needsSignIn }
        let links = nodes("//a[@href]")
        var cards: [Node: String] = [:]
        var orderedCards: [Node] = []
        for link in links {
            guard let id = orderID(link) else { continue }
            guard let card = ancestor(of: link, matching: { !Self.orderCardClasses.isDisjoint(with: classes($0)) }) else {
                throw ReadError.needsRenderedPage
            }
            if let existing = cards[card] {
                guard existing == id else { throw ReadError.needsRenderedPage }
            } else {
                cards[card] = id
                orderedCards.append(card)
            }
        }

        if cards.isEmpty {
            guard pageText().contains(Self.emptyText) else { throw ReadError.needsRenderedPage }
        }
        let purchases = try orderedCards.flatMap { card -> [AmazonOrderSnapshot.Purchase] in
            guard let id = cards[card] else { return [] }
            return try items(in: card, orderID: id)
        }
        if let year = AmazonOrderPageURL.year(url),
           !purchases.allSatisfy({ $0.date.hasSuffix(" \(year)") }) {
            throw ReadError.needsRenderedPage
        }
        let orderIDs = Set(cards.values)
        let next = try nextPage(links, at: url)
        if next == nil, !orderIDs.isEmpty {
            let disabledNext = """
            //*[contains(concat(' ', normalize-space(@class), ' '), ' a-pagination ')]
            //*[contains(concat(' ', normalize-space(@class), ' '), ' a-last ')
                and contains(concat(' ', normalize-space(@class), ' '), ' a-disabled ')]
            """
            let total = pageText().firstMatch(of: Self.orderTotal)
                .flatMap { Int($0.1.replacingOccurrences(of: ",", with: "")) }
            let reachedTotal = total.map { $0 - orderIDs.count == AmazonOrderPageURL.startIndex(url) } ?? false
            // A page can serve order cards but build the pager in JavaScript.
            // Require an explicit end marker or a displayed total before closing the window.
            guard !nodes(disabledNext).isEmpty || reachedTotal else {
                throw ReadError.needsRenderedPage
            }
        }
        return Page(orderIDs: orderIDs, purchases: purchases, next: next)
    }

    private func pageText() -> String {
        let text = nodes("//body//text()[not(ancestor::script or ancestor::style or ancestor::template)]")
            .map(content).joined(separator: " ")
        return normalize(text)
    }

    private func items(in card: Node, orderID: String) throws -> [AmazonOrderSnapshot.Purchase] {
        let printed = normalize(content(card))
        let date: String
        if let label = printed.firstMatch(of: Self.dateLabel),
           let raw = printed[label.range.upperBound...].prefixMatch(of: Self.datePattern) {
            date = String(raw.1)
        } else {
            let dateFields = """
            .//*[@data-testid = 'order-date' or @data-test-id = 'order-date' or
            contains(concat(' ', normalize-space(@class), ' '), ' order-date ')]
            """
            date = nodes(dateFields, in: card).first.flatMap {
                normalize(content($0)).firstMatch(of: Self.datePattern).map { String($0.1) }
            } ?? ""
        }

        let products = nodes(".//a[@href] | .//img[@alt]", in: card)
        var result: [AmazonOrderSnapshot.Purchase] = []
        var seen: Set<[String]> = []
        var foundProduct = false
        for node in products {
            let asin: String
            let title: String
            if name(node) == "a" {
                guard let item = attribute("href", node).firstMatch(of: Self.productPattern) else { continue }
                asin = String(item.1)
                let text = normalize(content(node))
                title = text.isEmpty ? nodes(".//img[@alt]", in: node).first.map { normalize(attribute("alt", $0)) } ?? "" : text
            } else {
                guard ancestor(of: node, within: card, matching: { parent in
                    attribute("href", parent).contains(Self.productPattern) || !attribute("data-asin", parent).isEmpty
                        || classes(parent).contains("item-view-img") || attribute("data-testid", parent) == "product-image"
                }) != nil else { continue }
                asin = ""
                title = normalize(attribute("alt", node))
            }
            guard !title.isEmpty, !asin.isEmpty || !title.contains(Self.placeholderProduct) else { continue }
            foundProduct = true
            guard !title.contains(Self.privateProduct) else { continue }
            let purchase = AmazonOrderSnapshot.Purchase(order: orderID, asin: asin, title: title, date: date)
            if seen.insert(purchase.id).inserted { result.append(purchase) }
        }
        // Do not treat an unhydrated card as an empty order.
        guard foundProduct else { throw ReadError.needsRenderedPage }
        let linkedTitles = Set(result.filter { !$0.asin.isEmpty }.map { $0.title.lowercased() })
        return result.filter { !$0.asin.isEmpty || !linkedTitles.contains($0.title.lowercased()) }
    }

    private func nextPage(_ links: [Node], at current: URL) throws -> URL? {
        func isLast(_ node: Node) -> Bool {
            classes(node).contains("a-last") && !classes(node).contains("a-disabled")
                && ancestor(of: node, matching: { classes($0).contains("a-pagination") }) != nil
        }
        for link in links {
            if attribute("rel", link).split(whereSeparator: \.isWhitespace).contains("next")
                || attribute("aria-label", link).lowercased() == "next page"
                || ancestor(of: link, matching: isLast) != nil {
                guard let url = linkURL(link, at: current) else { throw ReadError.needsRenderedPage }
                return url
            }
        }
        let unrecognized = """
        //*[contains(concat(' ', normalize-space(@class), ' '), ' a-pagination ')]
        //*[contains(concat(' ', normalize-space(@class), ' '), ' a-last ')
            and not(contains(concat(' ', normalize-space(@class), ' '), ' a-disabled '))]
        | //button[translate(@aria-label, 'ABCDEFGHIJKLMNOPQRSTUVWXYZ', 'abcdefghijklmnopqrstuvwxyz') = 'next page' and not(@disabled)]
        """
        guard nodes(unrecognized).isEmpty else { throw ReadError.needsRenderedPage }
        let currentIndex = AmazonOrderPageURL.index(current)
        let filter = AmazonOrderPageURL.timeFilter(current)
        return links.compactMap { link -> URL? in
            let href = attribute("href", link)
            guard href.contains("startIndex=") || (href.contains("page=")
                && ancestor(of: link, matching: { classes($0).contains("a-pagination") }) != nil) else { return nil }
            guard let url = linkURL(link, at: current), AmazonOrderPageURL.timeFilter(url) == filter,
                  AmazonOrderPageURL.index(url) > currentIndex else { return nil }
            return url
        }.min { AmazonOrderPageURL.index($0) < AmazonOrderPageURL.index($1) }
    }

    private func linkURL(_ link: Node, at current: URL) -> URL? {
        guard let url = URL(string: attribute("href", link), relativeTo: current)?.absoluteURL,
              AmazonOrderPageURL.isAllowed(url, host: current.host) else { return nil }
        return url
    }

    private func orderID(_ link: Node) -> String? {
        guard let match = attribute("href", link).firstMatch(of: Self.orderPattern) else { return nil }
        return (match.1 ?? match.2 ?? match.3).map(String.init)
    }

    private func ancestor(of node: Node, within boundary: Node? = nil, matching matches: (Node) -> Bool) -> Node? {
        var parent = node.pointee.parent
        while let current = parent, current != boundary, current.pointee.type == XML_ELEMENT_NODE {
            if matches(current) { return current }
            parent = current.pointee.parent
        }
        return nil
    }

    private func nodes(_ expression: String, in root: Node? = nil) -> [Node] {
        xpath.pointee.node = root
        let object = expression.utf8CString.withUnsafeBufferPointer { bytes in
            bytes.baseAddress?.withMemoryRebound(to: xmlChar.self, capacity: bytes.count) {
                xmlXPathEvalExpression($0, xpath)
            }
        }
        guard let object else { return [] }
        defer { xmlXPathFreeObject(object) }
        guard let set = object.pointee.nodesetval, let table = set.pointee.nodeTab else { return [] }
        return (0..<Int(set.pointee.nodeNr)).compactMap { table[$0] }
    }

    private func attribute(_ key: String, _ node: Node) -> String {
        let value = key.utf8CString.withUnsafeBufferPointer { bytes in
            bytes.baseAddress?.withMemoryRebound(to: xmlChar.self, capacity: bytes.count) { xmlGetProp(node, $0) }
        }
        return takeString(value)
    }

    private func content(_ node: Node) -> String { takeString(xmlNodeGetContent(node)) }

    private func takeString(_ bytes: UnsafeMutablePointer<xmlChar>?) -> String {
        guard let bytes else { return "" }
        defer { xmlFree(bytes) }
        return String(cString: bytes)
    }

    private func name(_ node: Node) -> String {
        node.pointee.name.map { String(cString: $0) } ?? ""
    }

    private func classes(_ node: Node) -> Set<String> {
        Set(attribute("class", node).split(whereSeparator: \.isWhitespace).map(String.init))
    }

    private func normalize(_ text: String) -> String {
        text.split(whereSeparator: \.isWhitespace).joined(separator: " ")
    }
}
