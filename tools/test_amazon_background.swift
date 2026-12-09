import Foundation

@main
struct AmazonBackgroundChecks {
    private static let root = "https://www.amazon.com/your-orders/orders"

    @MainActor
    static func main() async throws {
        let current = URL(string: root + "?timeFilter=year-2026")!
        let next = URL(string: current.absoluteString + "&startIndex=10")!
        let older = URL(string: root + "?timeFilter=year-2021")!
        let firstHTML = """
        <span>2 orders placed in</span>
        \(orderCard(id: "111-1111111-1111111", date: "October 2, 2026"))
        <ul class="a-pagination"><li class="a-last"><a href="\(next.absoluteString.replacingOccurrences(of: "&", with: "&amp;"))">Next</a></li></ul>
        """
        let lastHTML = """
        \(orderCard(id: "222-2222222-2222222", date: "October 1, 2026"))
        <ul class="a-pagination"><li class="a-last a-disabled">Next</li></ul>
        """
        let olderHTML = """
        <span>1 order placed in</span>
        \(orderCard(id: "333-3333333-3333333", date: "October 7, 2021"))
        """
        let first = try read(firstHTML, at: current)
        precondition(first.next == next)
        precondition(first.orderIDs.count == 1 && first.purchases.count == 1)
        precondition(first.purchases.first?.title == "中文 & English")
        precondition(first.purchases.first?.date == "October 2, 2026")

        let plan = AmazonOrderSnapshot.ScanPlan(
            windows: [.init(year: 2026, url: current), .init(year: 2021, url: older)],
            coverage: .advertisedYears, orders: first.purchases
        )
        let fixtures = [current: firstHTML, next: lastHTML, older: olderHTML]
        var events: [String] = []
        let result = try await AmazonOrderBackgroundReader.scan(plan, host: "www.amazon.com", onPage: { rows in
            events.append("saved \(rows.count)")
            await Task.yield()
        }) { url, year in
            events.append("read \(year ?? 0)/\(AmazonOrderPageURL.index(url))")
            return try read(fixtures[url]!, at: url)
        }
        precondition(result.orders.count == 3 && result.coverage == .advertisedYears)
        precondition(result.orders.last?.date == "October 7, 2021")
        precondition(events == ["read 2026/0", "saved 0", "read 2026/10", "saved 1", "read 2021/0", "saved 1"])

        let empty = try read("<body><div>No orders found</div></body>", at: current)
        precondition(empty.orderIDs.isEmpty && empty.next == nil)
        try expectBrowser(orderCard(id: "111-1111111-1111111", date: "October 2, 2026"), at: current)
        try expectBrowser(firstHTML.replacingOccurrences(of: "October 2, 2026", with: "October 2, 2025"), at: current)
        try expectBrowser(firstHTML.replacingOccurrences(of: "www.amazon.com", with: "amazon.com.example.org"), at: current)
        try expectBrowser("<script>let template = '0 orders placed in'</script>", at: current)
        do {
            _ = try read("<form action='/errors/validateCaptcha'><input id='captchacharacters'></form>", at: current)
            preconditionFailure("Accepted a verification page")
        } catch AmazonOrderHTML.ReadError.needsSignIn {}

        do {
            let repeated = AmazonOrderSnapshot.ScanPlan(
                windows: [.init(year: 2026, url: current)], coverage: .advertisedYears, orders: []
            )
            var saved = 0
            defer { precondition(saved == 1) }
            _ = try await AmazonOrderBackgroundReader.scan(repeated, host: "www.amazon.com", onPage: { saved += $0.count }) { _, _ in first }
            preconditionFailure("Accepted a repeated order page")
        } catch {}

        let cancellationPlan = AmazonOrderSnapshot.ScanPlan(
            windows: [.init(year: 2026, url: current)], coverage: .advertisedYears, orders: []
        )
        var committed = 0
        let task = Task {
            try await AmazonOrderBackgroundReader.scan(cancellationPlan, host: "www.amazon.com", onPage: {
                committed += $0.count
            }) { url, _ in
                if url == next { withUnsafeCurrentTask { $0?.cancel() } }
                return try read(fixtures[url]!, at: url)
            }
        }
        do {
            _ = try await task.value
            preconditionFailure("Reported a canceled scan as complete")
        } catch is CancellationError {}
        precondition(committed == 1)
        print("Amazon background HTML, year coverage, pagination, durable page order, verification and cancellation passed")
    }

    private static func expectBrowser(_ html: String, at url: URL) throws {
        do {
            _ = try read(html, at: url)
            preconditionFailure("An ambiguous order page was marked complete")
        } catch AmazonOrderHTML.ReadError.needsRenderedPage {}
    }

    private static func read(_ html: String, at url: URL) throws -> AmazonOrderHTML.Page {
        try AmazonOrderHTML.read(Data(html.utf8), encoding: "UTF-8", at: url)
    }

    private static func orderCard(id: String, date: String) -> String {
        """
        <div class="order-card js-order-card">
          <a href="/gp/your-account/order-details?orderID=\(id)">View order details</a>
          <div>Order placed <span>\(date)</span></div>
          <a href="/dp/B000012345"><img alt="中文 &amp; English">中文 &amp; English</a>
          <a href="/dp/B000012346">Prescription Rx</a>
        </div>
        """
    }
}
