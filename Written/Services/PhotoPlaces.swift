import CoreLocation
import MapKit
import UIKit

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

    private static func cacheURL(owner: String) -> URL {
        let dir = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0]
        try? FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        return dir.appendingPathComponent("photo-places.\(owner).json")
    }

    private static func loadCache(owner: String) -> Cache {
        guard let data = try? Data(contentsOf: cacheURL(owner: owner)),
              let cache = try? JSONDecoder().decode(Cache.self, from: data) else { return Cache() }
        return cache
    }

    private static func save(_ cache: Cache, owner: String) {
        guard !Task.isCancelled, AccountScope.current == owner else { return }
        #if DEBUG && WRITTEN_PHOTO_TIMING
        let item = PhotoTiming.nextID()
        let start = PhotoTiming.start("place_save", item)
        defer { PhotoTiming.end("place_save", item, start) }
        #endif
        if let data = try? JSONEncoder().encode(cache) { try? data.write(to: cacheURL(owner: owner), options: .atomic) }
    }

    static func forget(owner: String = AccountScope.current) { try? FileManager.default.removeItem(at: cacheURL(owner: owner)) }

    static func placeKey(_ c: CLLocationCoordinate2D) -> String {
        String(format: "%.3f,%.3f", c.latitude, c.longitude)
    }

    static func venueKey(_ c: CLLocationCoordinate2D) -> String {
        String(format: "%.4f,%.4f", c.latitude, c.longitude)
    }

    /// Snapshot the account's names once per manifest pass, not once per photo.
    static func ownerLookup(owner: String) -> (CLLocation) -> [String: Any] {
        let cache = loadCache(owner: owner)
        return { cached($0, in: cache) }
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

    /// Only place lookups share a representative. Photos and their evidence
    /// rows remain distinct even when all were taken in the same place.
    struct Spots {
        fileprivate var places: [String: (CLLocation, Int)] = [:]
        fileprivate var venues: [String: (CLLocation, Int)] = [:]

        mutating func add(_ location: CLLocation) {
            places[placeKey(location.coordinate), default: (location, 0)].1 += 1
            if location.horizontalAccuracy >= 0, location.horizontalAccuracy <= 100 {
                venues[venueKey(location.coordinate), default: (location, 0)].1 += 1
            }
        }
    }

    /// Look up what is not cached yet, busiest spots first, within `budget`
    /// seconds. Only a changed cache can add labels to the current inventory.
    static func resolve(_ locations: Spots, owner: String, budget: TimeInterval = 240) async
        -> (remaining: Int, changed: Bool) {
        #if DEBUG && WRITTEN_PHOTO_TIMING
        let pass = PhotoTiming.nextID()
        let prepare = PhotoTiming.start("place_prepare", pass)
        #endif
        var cache = loadCache(owner: owner)
        let deadline = Date().addingTimeInterval(budget)

        func ranked(_ spots: [String: (CLLocation, Int)], skip: (String) -> Bool) -> [CLLocation] {
            spots.filter { !skip($0.key) }.values.sorted { $0.1 > $1.1 }.map(\.0)
        }

        let placeSpots = ranked(locations.places, skip: { cache.places[$0] != nil })
        let venueSpots = ranked(locations.venues, skip: { cache.venues[$0] != nil })
        #if DEBUG && WRITTEN_PHOTO_TIMING
        PhotoTiming.end("place_prepare", pass, prepare)
        #endif

        // Alternate the two services so each keeps its own pace.
        let geocoder = CLGeocoder()
        var pi = 0, vi = 0
        var placesThrottled = false, venuesThrottled = false
        while !Task.isCancelled, AccountScope.current == owner, Date() < deadline,
              (pi < placeSpots.count && !placesThrottled) || (vi < venueSpots.count && !venuesThrottled) {
            // Spend a background transfer wake on the photos themselves.
            // Unresolved places stay owed until the app is active again.
            guard await UIApplication.shared.applicationState == .active else { break }
            if pi < placeSpots.count && !placesThrottled {
                #if DEBUG && WRITTEN_PHOTO_TIMING
                let item = PhotoTiming.nextID()
                let start = PhotoTiming.start("place_geocode", item)
                defer { PhotoTiming.end("place_geocode", item, start) }
                #endif
                let l = placeSpots[pi]
                do {
                    let mark = try await geocoder.reverseGeocodeLocation(l).first
                    cache.places[placeKey(l.coordinate)] = Place(
                        city: mark?.locality, neighbourhood: mark?.subLocality,
                        region: mark?.administrativeArea, country: mark?.country)
                    pi += 1
                } catch let error as CLError where error.code == .network {
                    #if DEBUG && WRITTEN_PHOTO_TIMING
                    PhotoTiming.mark("place_geocode_network", item)
                    #endif
                    placesThrottled = true      // Apple's limit; next connect
                } catch {
                    cache.places[placeKey(l.coordinate)] = Place()  // nothing there
                    pi += 1
                }
            }
            if vi < venueSpots.count && !venuesThrottled {
                #if DEBUG && WRITTEN_PHOTO_TIMING
                let item = PhotoTiming.nextID()
                let start = PhotoTiming.start("place_venue", item)
                defer { PhotoTiming.end("place_venue", item, start) }
                #endif
                let l = venueSpots[vi]
                do {
                    cache.venues[venueKey(l.coordinate)] = try await venue(near: l)
                    vi += 1
                } catch let error as MKError where error.code == .loadingThrottled {
                    #if DEBUG && WRITTEN_PHOTO_TIMING
                    PhotoTiming.mark("place_venue_throttled", item)
                    #endif
                    venuesThrottled = true
                } catch {
                    cache.venues[venueKey(l.coordinate)] = Venue()
                    vi += 1
                }
            }
            if (pi + vi) % 10 == 0 { save(cache, owner: owner) }
            #if DEBUG && WRITTEN_PHOTO_TIMING
            let pause = PhotoTiming.nextID()
            let sleepStart = PhotoTiming.start("place_sleep", pause)
            #endif
            try? await Task.sleep(nanoseconds: 1_300_000_000)
            #if DEBUG && WRITTEN_PHOTO_TIMING
            PhotoTiming.end("place_sleep", pause, sleepStart)
            #endif
        }
        let changed = pi + vi > 0
        if changed { save(cache, owner: owner) }
        return ((placeSpots.count - pi) + (venueSpots.count - vi), changed)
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
