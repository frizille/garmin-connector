import SwiftUI
import BackgroundTasks

@MainActor
final class BridgeModel: ObservableObject {
    @Published var origin = ""
    @Published var token = ""
    @Published var timezone = "America/New_York"
    @Published var confirmedRead = false
    @Published var status = "Configure the bridge and authorize Health access."
    @Published var running = false
    @Published var days = 30
    @Published var lastSuccess = UserDefaults.standard.object(forKey: "lastSuccess") as? Date
    private let importer = HealthImporter()
    static let taskID = "com.example.garminhealthbridge.refresh"

    init() {
        if let value = try? Vault.load() {
            origin = value.url.absoluteString
            timezone = value.timezone
            confirmedRead = UserDefaults.standard.bool(forKey: "confirmedRead")
        }
    }

    func save() {
        do {
            guard let url = URL(string: origin.trimmingCharacters(in: .whitespacesAndNewlines)),
                  url.scheme == "https", url.host != nil, url.user == nil, url.password == nil,
                  url.query == nil, url.fragment == nil, url.path.isEmpty || url.path == "/",
                  token.range(of: "^[0-9a-f]{64}$", options: .regularExpression) != nil,
                  token.count == 64, TimeZone(identifier: timezone) != nil else { throw BridgeError.configuration }
            try Vault.save(BridgeCredential(url: url, token: token, timezone: timezone))
            token = ""
            confirmedRead = false
            UserDefaults.standard.set(false, forKey: "confirmedRead")
            status = "Gateway saved in Keychain. Authorize Health access."
        } catch { status = error.localizedDescription }
    }

    func authorize() async {
        do {
            try await importer.authorize()
            status = "Write access granted. Confirm both read permissions are also enabled."
        } catch { status = error.localizedDescription }
    }

    func confirmRead(_ allowed: Bool) {
        confirmedRead = allowed
        UserDefaults.standard.set(allowed, forKey: "confirmedRead")
        if allowed { schedule() }
    }

    func schedule() {
        let request = BGAppRefreshTaskRequest(identifier: Self.taskID)
        request.earliestBeginDate = Date(timeIntervalSinceNow: 60*60)
        do { try BGTaskScheduler.shared.submit(request) }
        catch { /* foreground sync still works */ }
    }

    func sync(days: Int, background: Bool = false) async {
        guard !running, confirmedRead else { return }
        running = true
        defer { running = false }
        var totals = ImportCount()
        do {
            let credential = try Vault.load()
            guard let zone = TimeZone(identifier: credential.timezone) else { throw BridgeError.configuration }
            let gateway = Gateway(credential: credential)
            var calendar = Calendar(identifier: .gregorian)
            calendar.timeZone = zone
            let today = calendar.startOfDay(for: Date())
            let formatter = DateFormatter()
            formatter.calendar = calendar
            formatter.timeZone = zone
            formatter.locale = Locale(identifier: "en_US_POSIX")
            formatter.dateFormat = "yyyy-MM-dd"
            try importer.verifyWrite()
            let startTime = Date()
            let cursor = min(max(UserDefaults.standard.integer(forKey: "historyCursor"), 2), 29)
            let offsets = background ? [0, 1, cursor] : Array(0..<min(max(days,1),90))
            for offset in offsets {
                try Task.checkCancellation()
                if background && Date().timeIntervalSince(startTime) > 15 { break }
                guard let day = calendar.date(byAdding: .day, value: -offset, to: today) else {
                    throw BridgeError.invalidData
                }
                let data = try await gateway.day(formatter.string(from: day))
                let result = try await importer.reconcile(data, completedDay: offset > 0)
                totals.inserted += result.inserted
                totals.skipped += result.skipped
                totals.emptyDays += result.emptyDays
                totals.processedDays += 1
                if background && offset == cursor {
                    UserDefaults.standard.set(cursor == 29 ? 2 : cursor+1, forKey: "historyCursor")
                }
                status = "Processed \(totals.processedDays) days: \(totals.inserted) added, \(totals.skipped) existing, \(totals.emptyDays) empty."
            }
            if totals.processedDays == offsets.count {
                lastSuccess = Date()
                UserDefaults.standard.set(lastSuccess, forKey: "lastSuccess")
            } else {
                status += " Partial refresh; the next run retries the recent window."
            }
        } catch {
            status = "Stopped after \(totals.processedDays) days (\(totals.inserted) added). \(error.localizedDescription)"
        }
    }

    func backgroundRefresh() async {
        if confirmedRead { schedule() }
        await sync(days: 3, background: true)
    }
}

struct ContentView: View {
    @ObservedObject var model: BridgeModel
    var body: some View {
        NavigationStack {
            Form {
                Section("Gateway") {
                    TextField("HTTPS gateway origin", text: $model.origin)
                        .keyboardType(.URL).textInputAutocapitalization(.never).autocorrectionDisabled()
                    SecureField("64-character bridge token", text: $model.token)
                        .textInputAutocapitalization(.never).autocorrectionDisabled()
                    TextField("Time zone", text: $model.timezone)
                        .textInputAutocapitalization(.never).autocorrectionDisabled()
                    Button("Save gateway") { model.save() }.disabled(model.running)
                }
                Section("Apple Health") {
                    Button("Authorize Heart Rate access") { Task { await model.authorize() } }
                        .disabled(model.running)
                    Toggle("I enabled reading and writing for both heart rate types",
                           isOn: Binding(get: { model.confirmedRead }, set: { model.confirmRead($0) }))
                        .disabled(model.running)
                    Text("HealthKit does not disclose denied read access. Verify both read permissions in Settings before importing.")
                        .font(.footnote).foregroundStyle(.secondary)
                }
                Section("Synchronization") {
                    Stepper("Lookback: \(model.days) days", value: $model.days, in: 1...90)
                    Button(model.running ? "Synchronizing..." : "Sync now") {
                        Task { await model.sync(days: model.days) }
                    }.disabled(model.running || !model.confirmedRead)
                    if model.running { ProgressView() }
                    Text(model.status)
                    if let last = model.lastSuccess {
                        LabeledContent("Last complete batch", value: last.formatted())
                    }
                    Text("Background refresh is opportunistic. Today's resting rate is imported after the day ends; existing Health samples are not changed.")
                        .font(.footnote).foregroundStyle(.secondary)
                }
            }
            .navigationTitle("Garmin Health Bridge")
        }
    }
}

@main
@MainActor
struct HealthBridgeApp: App {
    @StateObject private var model = BridgeModel()
    var body: some Scene {
        WindowGroup {
            ContentView(model: model)
                .task { if model.confirmedRead { model.schedule() } }
        }
        .backgroundTask(.appRefresh(BridgeModel.taskID)) {
            await model.backgroundRefresh()
        }
    }
}
