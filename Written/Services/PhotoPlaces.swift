import CoreLocation
import MapKit

/// **Where an internal tester's photo was taken, as names, never coordinates**
/// (owner, 2026-11-29: "we need to at least know what city or what restaurant
/// if possible"). Feeds `LibraryPhotoUploader`'s manifest only — collaborators'
/// photos, the same double gate.
///
/// - **City, neighbourhood, region, country** from Apple's reverse geocoder,
///   looked up once per ~110 m spot (coordinates rounded to 3 decimals).
/// - **The nearest named venue** — restaurant, café, bar, museum, park,
///   stadium… — from MapKit's points-of-interest search within 60 m, once per
///   ~11 m spot (4 decimals). **It is an inference, not a fact**: the closest
///   venue to where the photo was taken, kept as `venue` with its category and
///   distance, and the runners-up in `nearby` so a dense street reads as
///   ambiguous rather than certain. Skipped when the fix itself is coarser than
///   100 m.
/// - **No coordinate is kept, here or in the manifest**: the rounded spot is a
///   cache key on the phone and never leaves it.
/// - **Apple throttles both services** (~50 a minute). Spots are looked up most
///   photographed first, paced, within a time budget; a throttle ends the run
///   and the rest are picked up on the next connect. Answers — including "no
///   venue here" — are cached per account so nothing is asked twice.
enum PhotoPlaces {
    struct Place: Codable {
        var city: String?
        var neighbourhood: String?
        var region: String?
        var country: String?
    }

    struct Venue: Codable {
        var name: String?
        var category: String?
        var distance: Int?
        var nearby: [String] = []
    }

    private struct Cache: Codable {
        var places: [String: Place] = [:]
        var venues: [String: Venue] = [:]
    }

    private static var cacheURL: URL {
        let dir = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0]
        try? FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        return dir.appendingPathComponent(AccountScope.key("photo-places") + ".json")
    }

    private static func loadCache() -> Cache {
        guard let data = try? Data(contentsOf: cacheURL),
              let cache = try? JSONDecoder().decode(Cache.self, from: data) else { return Cache() }
        return cache
    }

    private static func save(_ cache: Cache) {
        if let data = try? JSONEncoder().encode(cache) { try? data.write(to: cacheURL, options: .atomic) }
    }

    static func forget() { try? FileManager.default.removeItem(at: cacheURL) }

    static func placeKey(_ c: CLLocationCoordinate2D) -> String {
        String(format: "%.3f,%.3f", c.latitude, c.longitude)
    }

    static func venueKey(_ c: CLLocationCoordinate2D) -> String {
        String(format: "%.4f,%.4f", c.latitude, c.longitude)
    }

    /// The manifest fields for one location, from the cache only.
    static func fields(for location: CLLocation) -> [String: Any] {
        cached(location, in: loadCache())
    }

    private static func cached(_ location: CLLocation, in cache: Cache) -> [String: Any] {
        var out: [String: Any] = [:]
        if let p = cache.places[placeKey(location.coordinate)] {
            if let v = p.city { out["city"] = v }
            if let v = p.neighbourhood { out["neighbourhood"] = v }
            if let v = p.region { out["region"] = v }
            if let v = p.country { out["country"] = v }
        }
        if let v = cache.venues[venueKey(location.coordinate)], let name = v.name {
            out["venue"] = name
            if let c = v.category { out["venue_category"] = c }
            if let d = v.distance { out["venue_distance_m"] = d }
            if !v.nearby.isEmpty { out["nearby"] = v.nearby }
        }
        return out
    }

    /// Look up what is not cached yet, busiest spots first, within `budget`
    /// seconds. Returns how many spots are still owed.
    @discardableResult
    static func resolve(_ locations: [CLLocation], budget: TimeInterval = 240) async -> Int {
        var cache = loadCache()
        let deadline = Date().addingTimeInterval(budget)

        func ranked(_ key: (CLLocationCoordinate2D) -> String, skip: (String) -> Bool,
                    usable: (CLLocation) -> Bool = { _ in true }) -> [CLLocation] {
            var counts: [String: (CLLocation, Int)] = [:]
            for l in locations where usable(l) {
                let k = key(l.coordinate)
                guard !skip(k) else { continue }
                counts[k] = (counts[k]?.0 ?? l, (counts[k]?.1 ?? 0) + 1)
            }
            return counts.values.sorted { $0.1 > $1.1 }.map(\.0)
        }

        let placeSpots = ranked(placeKey, skip: { cache.places[$0] != nil })
        let venueSpots = ranked(venueKey, skip: { cache.venues[$0] != nil },
                                usable: { $0.horizontalAccuracy >= 0 && $0.horizontalAccuracy <= 100 })

        // Alternate the two services so each keeps its own pace.
        let geocoder = CLGeocoder()
        var pi = 0, vi = 0
        var placesThrottled = false, venuesThrottled = false
        while Date() < deadline, (pi < placeSpots.count && !placesThrottled) || (vi < venueSpots.count && !venuesThrottled) {
            if pi < placeSpots.count && !placesThrottled {
                let l = placeSpots[pi]
                do {
                    let mark = try await geocoder.reverseGeocodeLocation(l).first
                    cache.places[placeKey(l.coordinate)] = Place(
                        city: mark?.locality, neighbourhood: mark?.subLocality,
                        region: mark?.administrativeArea, country: mark?.country)
                    pi += 1
                } catch let error as CLError where error.code == .network {
                    placesThrottled = true      // Apple's limit; next connect
                } catch {
                    cache.places[placeKey(l.coordinate)] = Place()  // nothing there
                    pi += 1
                }
            }
            if vi < venueSpots.count && !venuesThrottled {
                let l = venueSpots[vi]
                do {
                    cache.venues[venueKey(l.coordinate)] = try await venue(near: l)
                    vi += 1
                } catch let error as MKError where error.code == .loadingThrottled {
                    venuesThrottled = true
                } catch {
                    cache.venues[venueKey(l.coordinate)] = Venue()
                    vi += 1
                }
            }
            if (pi + vi) % 10 == 0 { save(cache) }
            try? await Task.sleep(nanoseconds: 1_300_000_000)
        }
        save(cache)
        return (placeSpots.count - pi) + (venueSpots.count - vi)
    }

    private static func venue(near location: CLLocation) async throws -> Venue {
        let request = MKLocalPointsOfInterestRequest(center: location.coordinate, radius: 60)
        let response = try await MKLocalSearch(request: request).start()
        let items = response.mapItems
            .compactMap { item -> (MKMapItem, Int)? in
                guard let at = item.placemark.location, item.name != nil else { return nil }
                return (item, Int(at.distance(from: location).rounded()))
            }
            .sorted { $0.1 < $1.1 }
        guard let (best, distance) = items.first else { return Venue() }
        return Venue(
            name: best.name,
            category: best.pointOfInterestCategory.map { $0.rawValue.replacingOccurrences(of: "MKPOICategory", with: "") },
            distance: distance,
            nearby: items.dropFirst().prefix(3).compactMap { item, d in item.name.map { "\($0) (\(d) m)" } })
    }
}
