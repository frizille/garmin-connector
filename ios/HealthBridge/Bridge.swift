import Foundation
import HealthKit
import Security

struct BridgeCredential: Codable {
    let url: URL
    let token: String
    let timezone: String
}
enum BridgeError: LocalizedError {
    case configuration, keychain, response(Int), invalidData, permission
    var errorDescription: String? {
        switch self {
        case .configuration: return "Enter the HTTPS gateway origin and 64-character bridge token."
        case .keychain: return "Keychain access failed."
        case .response(let status): return "Gateway returned HTTP \(status). Retry after checking configuration."
        case .invalidData: return "Gateway returned unexpected data. No inferred readings were imported."
        case .permission: return "Enable both read and write Heart Rate and Resting Heart Rate permissions in Health."
        }
    }
}

enum Vault {
    private static let query: [String: Any] = [
        kSecClass as String: kSecClassGenericPassword,
        kSecAttrService as String: "GarminHealthBridge",
        kSecAttrAccount as String: "gateway"
    ]
    static func save(_ value: BridgeCredential) throws {
        let data = try JSONEncoder().encode(value)
        let attrs: [String: Any] = [
            kSecValueData as String: data,
            kSecAttrAccessible as String: kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly
        ]
        let status = SecItemUpdate(query as CFDictionary, attrs as CFDictionary)
        if status == errSecItemNotFound {
            guard SecItemAdd(query.merging(attrs) { _, new in new } as CFDictionary, nil) == errSecSuccess else {
                throw BridgeError.keychain
            }
        } else if status != errSecSuccess { throw BridgeError.keychain }
    }
    static func load() throws -> BridgeCredential {
        var q = query
        q[kSecReturnData as String] = true
        q[kSecMatchLimit as String] = kSecMatchLimitOne
        var result: CFTypeRef?
        guard SecItemCopyMatching(q as CFDictionary, &result) == errSecSuccess,
              let data = result as? Data else { throw BridgeError.keychain }
        return try JSONDecoder().decode(BridgeCredential.self, from: data)
    }
}

struct DayData: Decodable {
    struct Sample: Decodable {
        let timestamp_ms: Int64
        let bpm: Double
    }
    let date: String
    let start_ms: Int64
    let end_ms: Int64
    let resting_bpm: Double?
    let samples: [Sample]
}

final class NoRedirect: NSObject, URLSessionTaskDelegate {
    func urlSession(_ session: URLSession, task: URLSessionTask,
                    willPerformHTTPRedirection response: HTTPURLResponse,
                    newRequest request: URLRequest,
                    completionHandler: @escaping (URLRequest?) -> Void) {
        completionHandler(nil)
    }
}

struct Gateway {
    let credential: BridgeCredential
    func day(_ day: String) async throws -> DayData {
        var parts = URLComponents(url: credential.url, resolvingAgainstBaseURL: false)!
        parts.path = "/v1/health/heart-rate"
        parts.queryItems = [URLQueryItem(name: "date", value: day)]
        guard let url = parts.url else { throw BridgeError.configuration }
        var request = URLRequest(url: url, cachePolicy: .reloadIgnoringLocalCacheData, timeoutInterval: 20)
        request.setValue("Bearer " + credential.token, forHTTPHeaderField: "Authorization")
        let configuration = URLSessionConfiguration.ephemeral
        configuration.urlCache = nil
        configuration.httpCookieStorage = nil
        let session = URLSession(configuration: configuration, delegate: NoRedirect(), delegateQueue: nil)
        defer { session.finishTasksAndInvalidate() }
        let (data, response) = try await session.data(for: request)
        guard let http = response as? HTTPURLResponse else { throw BridgeError.invalidData }
        guard http.statusCode == 200 else { throw BridgeError.response(http.statusCode) }
        let dayData = try JSONDecoder().decode(DayData.self, from: data)
        guard dayData.date == day, dayData.end_ms > dayData.start_ms,
              dayData.end_ms - dayData.start_ms <= 26*3600000 else { throw BridgeError.invalidData }
        return dayData
    }
}

struct ImportCount {
    var inserted = 0
    var skipped = 0
    var emptyDays = 0
    var processedDays = 0
}

@MainActor
final class HealthImporter {
    let store = HKHealthStore()
    let hr = HKQuantityType.quantityType(forIdentifier: .heartRate)!
    let resting = HKQuantityType.quantityType(forIdentifier: .restingHeartRate)!
    let unit = HKUnit.count().unitDivided(by: .minute())
    var types: Set<HKQuantityType> { [hr, resting] }

    func authorize() async throws {
        guard HKHealthStore.isHealthDataAvailable() else { throw BridgeError.permission }
        try await store.requestAuthorization(toShare: [hr, resting], read: [hr, resting])
        try verifyWrite()
    }
    func verifyWrite() throws {
        guard HKHealthStore.isHealthDataAvailable(),
              types.allSatisfy({ store.authorizationStatus(for: $0) == .sharingAuthorized }) else {
            throw BridgeError.permission
        }
    }
    func existing(_ type: HKQuantityType, start: Date, end: Date) async throws -> [HKQuantitySample] {
        try await withCheckedThrowingContinuation { continuation in
            let predicate = HKQuery.predicateForSamples(withStart: start, end: end, options: .strictStartDate)
            let query = HKSampleQuery(sampleType: type, predicate: predicate,
                                     limit: HKObjectQueryNoLimit, sortDescriptors: nil) { _, samples, error in
                if let error { continuation.resume(throwing: error) }
                else if let samples = samples as? [HKQuantitySample] { continuation.resume(returning: samples) }
                else { continuation.resume(throwing: BridgeError.invalidData) }
            }
            store.execute(query)
        }
    }
    func valid(_ bpm: Double) -> Bool { bpm.isFinite && bpm > 0 && bpm <= 300 }
    func sample(_ type: HKQuantityType, _ bpm: Double, _ date: Date, _ id: String) -> HKQuantitySample {
        HKQuantitySample(type: type, quantity: HKQuantity(unit: unit, doubleValue: bpm),
                         start: date, end: date, metadata: [
                            HKMetadataKeySyncIdentifier: "garmin-bridge:" + id,
                            HKMetadataKeySyncVersion: 1,
                            HKMetadataKeyWasUserEntered: false
                         ])
    }
    func reconcile(_ data: DayData, completedDay: Bool) async throws -> ImportCount {
        try verifyWrite()
        try Task.checkCancellation()
        let start = Date(timeIntervalSince1970: Double(data.start_ms)/1000)
        let end = Date(timeIntervalSince1970: Double(data.end_ms)/1000)
        var count = ImportCount()
        var newSamples = [HKQuantitySample]()
        // Check all sources. A same-day resting value already in Health takes precedence.
        if completedDay, let bpm = data.resting_bpm {
            guard valid(bpm) else { throw BridgeError.invalidData }
            if try await existing(resting, start: start, end: end).isEmpty {
                newSamples.append(sample(resting, bpm, start, "rhr:" + data.date))
            } else { count.skipped += 1 }
        }
        if !data.samples.isEmpty {
            guard data.samples.allSatisfy({ valid($0.bpm) && $0.timestamp_ms >= data.start_ms - 86400000 && $0.timestamp_ms < data.end_ms + 86400000 }) else {
                throw BridgeError.invalidData
            }
            let times = data.samples.map { $0.timestamp_ms }
            let minTime = Date(timeIntervalSince1970: Double(times.min()!)/1000 - 1)
            let maxTime = Date(timeIntervalSince1970: Double(times.max()!)/1000 + 2)
            let records = try await existing(hr, start: minTime, end: maxTime)
            let occupied = Set(records.map { Int64($0.startDate.timeIntervalSince1970.rounded()) })
            var seen = Set<Int64>()
            for row in data.samples {
                let seconds = Int64((Double(row.timestamp_ms)/1000).rounded())
                if !seen.insert(row.timestamp_ms).inserted ||
                    occupied.contains(seconds) || occupied.contains(seconds-1) || occupied.contains(seconds+1) {
                    count.skipped += 1
                } else {
                    let date = Date(timeIntervalSince1970: Double(row.timestamp_ms)/1000)
                    guard date <= Date() else { continue }
                    newSamples.append(sample(hr, row.bpm, date, "hr:" + String(row.timestamp_ms)))
                }
            }
        }
        try Task.checkCancellation()
        if !newSamples.isEmpty {
            try await store.save(newSamples)
            count.inserted = newSamples.count
        }
        count.emptyDays = data.resting_bpm == nil && data.samples.isEmpty ? 1 : 0
        count.processedDays = 1
        return count
    }
}
