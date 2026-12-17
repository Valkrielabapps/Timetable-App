import Foundation
import SwiftUI
import UserNotifications

@MainActor
final class AppStore: ObservableObject {
    @Published var isStarting = true
    @Published var user: User?
    @Published var schools: [School] = []
    @Published var selectedSchool: School?
    @Published var snapshot: SchoolSnapshot?
    @Published var isRefreshing = false
    @Published var isBusy = false
    @Published var isOffline = false
    @Published var errorMessage: String?
    @Published var theme = UserDefaults.standard.string(forKey: "theme") ?? "system"
    @Published var notifyCover = UserDefaults.standard.bool(forKey: "notifyCover")
    @Published var selectedTeachers: [String: Int] = UserDefaults.standard.dictionary(forKey: "selectedTeachers") as? [String: Int] ?? [:]

    let api = APIClient()
    private let tokens = SecureTokenStore()
    private let cacheFolder: URL = {
        let base = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0]
        let folder = base.appendingPathComponent("RivelleCache", isDirectory: true)
        try? FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
        return folder
    }()

    var isAdmin: Bool { selectedSchool?.isAdmin == true }
    var currentTeacher: Teacher? {
        guard let snapshot else { return nil }
        if let school = selectedSchool, let id = selectedTeachers[String(school.id)], let teacher = snapshot.teachers.first(where: { $0.id == id }) {
            return teacher
        }
        guard let email = user?.email else { return nil }
        return snapshot.teachers.first { $0.email?.caseInsensitiveCompare(email) == .orderedSame }
    }

    var myCover: [MyCoverItem] {
        guard let teacher = currentTeacher, let snapshot else { return [] }
        let periods = Dictionary(uniqueKeysWithValues: snapshot.periods.map { ($0.id, $0) })
        let sections = Dictionary(uniqueKeysWithValues: snapshot.sections.map { ($0.id, $0.label) })
        let teachers = Dictionary(uniqueKeysWithValues: snapshot.teachers.map { ($0.id, $0.name) })
        let subjectNames = Dictionary((snapshot.timetable?.entries ?? []).map { ($0.subjectId, $0.subjectName) }, uniquingKeysWith: { first, _ in first })
        return snapshot.covers.flatMap { cover -> [MyCoverItem] in
            guard let date = cover.date else { return [] }
            return cover.changes.compactMap { change in
                guard change.substituteId == teacher.id else { return nil }
                let period = periods[change.periodId]
                return MyCoverItem(
                    date: date,
                    periodId: change.periodId,
                    periodLabel: period?.shortName ?? "",
                    order: period?.order ?? 0,
                    classGroup: sections[change.classGroupId] ?? "A class",
                    subject: change.subjectId.flatMap { subjectNames[$0] } ?? "",
                    forTeacher: teachers[change.absentTeacherId] ?? ""
                )
            }
        }
        .uniquedBy(\.id)
        .sorted { ($0.date, $0.order, $0.classGroup) < ($1.date, $1.order, $1.classGroup) }
    }

    func start() async {
        defer { isStarting = false }
        guard let token = tokens.read() else { return }
        api.setToken(token)
        restoreAccountCache()
        do {
            let fresh: User = try await api.get("auth/me")
            user = fresh
            let fetched: [School] = try await api.get("schools")
            schools = fetched
            persistAccountCache()
            let remembered = UserDefaults.standard.integer(forKey: "selectedSchoolId")
            let pick = fetched.first(where: { $0.id == remembered }) ?? fetched.singleOrNil
            if let pick {
                selectedSchool = pick
                await refresh()
            }
        } catch let error as RivelleAPIError {
            if error.status == 401 {
                signOut()
            } else {
                isOffline = true
                if selectedSchool == nil, let cached = schools.first(where: { $0.id == UserDefaults.standard.integer(forKey: "selectedSchoolId") }) {
                    selectedSchool = cached
                    restoreSchoolCache(cached.id)
                }
                if user == nil { errorMessage = error.localizedDescription }
            }
        } catch {
            errorMessage = error.localizedDescription
        }
    }

    func signIn(email: String, password: String) async {
        isBusy = true
        errorMessage = nil
        defer { isBusy = false }
        do {
            let result: TokenResponse = try await api.post("auth/login", body: LoginRequest(email: email.trimmingCharacters(in: .whitespacesAndNewlines), password: password))
            tokens.write(result.accessToken)
            api.setToken(result.accessToken)
            user = result.user
            try await loadSchools()
        } catch { errorMessage = error.localizedDescription }
    }

    func requestPasswordReset(email: String) async throws {
        let _: EmptyResponse = try await api.post(
            "auth/forgot-password",
            body: ForgotPasswordRequest(email: email.trimmingCharacters(in: .whitespacesAndNewlines))
        )
    }

    func acceptTerms() async {
        guard let user else { return }
        isBusy = true
        errorMessage = nil
        defer { isBusy = false }
        do {
            let updated: User = try await api.post("auth/accept-terms", body: TermsRequest(version: user.termsVersion))
            self.user = updated
            if schools.isEmpty { try await loadSchools() }
        } catch { errorMessage = error.localizedDescription }
    }

    private func loadSchools() async throws {
        guard let user else { return }
        let fetched: [School] = try await api.get("schools")
        schools = fetched
        persistAccountCache()
        let remembered = UserDefaults.standard.integer(forKey: "selectedSchoolId")
        if let pick = fetched.first(where: { $0.id == remembered }) ?? fetched.singleOrNil {
            await chooseSchool(pick)
        }
    }

    func chooseSchool(_ school: School) async {
        selectedSchool = school
        UserDefaults.standard.set(school.id, forKey: "selectedSchoolId")
        restoreSchoolCache(school.id)
        await refresh()
    }

    func switchSchool() {
        selectedSchool = nil
        snapshot = nil
        UserDefaults.standard.removeObject(forKey: "selectedSchoolId")
    }

    func refresh() async {
        guard let school = selectedSchool else { return }
        isRefreshing = true
        errorMessage = nil
        defer { isRefreshing = false }
        do {
            async let periods: [Period] = api.get("periods", query: [.init(name: "school_id", value: String(school.id))])
            async let teachers: [Teacher] = api.get("teachers", query: [.init(name: "school_id", value: String(school.id))])
            async let sections: [ClassGroup] = api.get("class-groups", query: [.init(name: "school_id", value: String(school.id))])
            async let versions: [TimetableSummary] = api.get("timetables", query: [.init(name: "school_id", value: String(school.id))])
            async let covers: [CoverLog] = api.get("schools/\(school.id)/substitutions")
            async let gradeParts: [GradePart] = (try? await api.get("schools/\(school.id)/grade-categories")) ?? []
            let (periodRows, teacherRows, sectionRows, versionRows, coverRows, gradeRows) = try await (periods, teachers, sections, versions, covers, gradeParts)
            let version = versionRows.first(where: \.isCurrent)
                ?? versionRows.filter { $0.status == "draft" }.max(by: { ($0.versionNumber ?? $0.id) < ($1.versionNumber ?? $1.id) })
            var timetable: Timetable?
            if let version {
                // Changed as a local copy, then stored: reading and writing
                // `timetable` in one statement is an overlapping access.
                var loaded: Timetable = try await api.get("timetables/\(version.id)")
                let names = Dictionary(uniqueKeysWithValues: sectionRows.map { ($0.id, $0.label) })
                loaded.entries = loaded.entries.map { row in
                    var updated = row
                    updated.classGroupName = names[row.classGroupId] ?? row.classGroupName
                    return updated
                }
                timetable = loaded
            }
            let parts = Dictionary(gradeRows.compactMap { row -> (String, String)? in
                guard let category = row.category else { return nil }
                return (row.grade, category)
            }, uniquingKeysWith: { first, _ in first })
            let updated = SchoolSnapshot(periods: periodRows, teachers: teacherRows, sections: sectionRows,
                                         timetable: timetable, gradeParts: parts, covers: coverRows)
            snapshot = updated
            persistSchoolCache(updated, schoolId: school.id)
            isOffline = false
            await notifyNewCoverIfNeeded()
        } catch let error as RivelleAPIError {
            if error.status == 401 { signOut() }
            else if error.status == nil { isOffline = true }
            else { errorMessage = error.localizedDescription }
            if snapshot == nil { restoreSchoolCache(school.id) }
        } catch {
            errorMessage = error.localizedDescription
            if snapshot == nil { restoreSchoolCache(school.id) }
        }
    }

    func saveCover(_ body: CoverRequest) async throws {
        let _: CoverLog = try await api.post("schools/\(selectedSchool!.id)/substitutions", body: body)
        let logs: [CoverLog] = try await api.get("schools/\(selectedSchool!.id)/substitutions")
        snapshot?.covers = logs
        if let snapshot { persistSchoolCache(snapshot, schoolId: selectedSchool!.id) }
    }

    func summary(date: String, category: String?) async throws -> CoverSummary {
        var query = [URLQueryItem(name: "date", value: date)]
        if let category { query.append(.init(name: "category", value: category)) }
        do {
            let value: CoverSummary = try await api.get("schools/\(selectedSchool!.id)/substitutions/summary", query: query)
            isOffline = false
            return value
        } catch let error as RivelleAPIError {
            if error.status == 401 { signOut() }
            else if error.status == nil { isOffline = true }
            else { errorMessage = error.localizedDescription }
            throw error
        }
    }

    func emailCover(date: String, category: String?) async throws -> NotifyResult {
        let request = NotifyRequest(date: date, category: category)
        return try await api.post("schools/\(selectedSchool!.id)/substitutions/notify", body: request)
    }

    func setCurrentTeacher(_ id: Int?) {
        guard let school = selectedSchool else { return }
        if let id { selectedTeachers[String(school.id)] = id }
        else { selectedTeachers.removeValue(forKey: String(school.id)) }
        UserDefaults.standard.set(selectedTeachers, forKey: "selectedTeachers")
        if notifyCover, let teacher = currentTeacher {
            let baseline = myCover.filter { $0.date >= Date().apiDay }.map(\.id)
            UserDefaults.standard.set(baseline, forKey: coverNotificationKey(schoolId: school.id, teacherId: teacher.id))
        }
    }

    func setTheme(_ theme: String) {
        self.theme = theme
        UserDefaults.standard.set(theme, forKey: "theme")
    }

    func setNotifyCover(_ enabled: Bool) {
        notifyCover = enabled
        UserDefaults.standard.set(enabled, forKey: "notifyCover")
        if enabled, let school = selectedSchool, let teacher = currentTeacher {
            let baseline = myCover.filter { $0.date >= Date().apiDay }.map(\.id)
            UserDefaults.standard.set(baseline, forKey: coverNotificationKey(schoolId: school.id, teacherId: teacher.id))
        }
    }

    private func notifyNewCoverIfNeeded() async {
        guard notifyCover, let school = selectedSchool, let teacher = currentTeacher else { return }
        let center = UNUserNotificationCenter.current()
        let status = await center.notificationSettings()
        guard status.authorizationStatus == .authorized || status.authorizationStatus == .provisional else { return }
        let key = coverNotificationKey(schoolId: school.id, teacherId: teacher.id)
        let upcoming = myCover.filter { $0.date >= Date().apiDay }
        let currentIds = Set(upcoming.map(\.id))
        let existing = Set(UserDefaults.standard.stringArray(forKey: key) ?? []).intersection(currentIds)
        UserDefaults.standard.set(Array(existing), forKey: key)
        let newItems = upcoming.filter { !existing.contains($0.id) }
        guard !newItems.isEmpty else { return }

        let content = UNMutableNotificationContent()
        content.title = newItems.count == 1
            ? "Cover assigned · \(newItems[0].classGroup)"
            : "\(newItems.count) cover lessons assigned"
        let first = newItems[0]
        let day = first.date == Date().apiDay ? "today" : (first.date.apiDate?.formatted(date: .abbreviated, time: .omitted) ?? first.date)
        let lesson = [first.periodLabel, first.classGroup, first.subject].filter { !$0.isEmpty }.joined(separator: " · ")
        content.body = newItems.count == 1 ? "\(lesson), \(day)" : "\(lesson), \(day) and \(newItems.count - 1) more. Open Rivelle to view them."
        content.sound = .default

        do {
            let request = UNNotificationRequest(identifier: "cover-\(UUID().uuidString)", content: content, trigger: nil)
            try await center.add(request)
            UserDefaults.standard.set(Array(existing.union(newItems.map(\.id))), forKey: key)
        } catch {
            // Keep these assignments unseen so a later refresh can retry.
        }
    }

    private func coverNotificationKey(schoolId: Int, teacherId: Int) -> String {
        "coverNotifications-\(user?.id ?? 0)-\(schoolId)-\(teacherId)"
    }

    func signOut() {
        tokens.write(nil)
        api.setToken(nil)
        user = nil
        schools = []
        selectedSchool = nil
        snapshot = nil
        errorMessage = nil
        isOffline = false
        UserDefaults.standard.removeObject(forKey: "selectedSchoolId")
        try? FileManager.default.removeItem(at: cacheFolder)
        try? FileManager.default.createDirectory(at: cacheFolder, withIntermediateDirectories: true)
    }

    private func persistAccountCache() {
        guard let user else { return }
        saveCache(PersistedAccount(user: user, schools: schools), name: "account.json")
    }
    private func restoreAccountCache() {
        let value: PersistedAccount? = readCache("account.json")
        user = value?.user
        schools = value?.schools ?? []
    }
    private func persistSchoolCache(_ value: SchoolSnapshot, schoolId: Int) { saveCache(value, name: "school-\(schoolId).json") }
    private func restoreSchoolCache(_ schoolId: Int) { snapshot = readCache("school-\(schoolId).json") }

    private func saveCache<T: Encodable>(_ value: T, name: String) {
        guard let data = try? JSONEncoder().encode(value) else { return }
        try? data.write(to: cacheFolder.appendingPathComponent(name), options: .atomic)
    }
    private func readCache<T: Decodable>(_ name: String) -> T? {
        guard let data = try? Data(contentsOf: cacheFolder.appendingPathComponent(name)) else { return nil }
        return try? JSONDecoder().decode(T.self, from: data)
    }
}

private struct PersistedAccount: Codable {
    let user: User
    let schools: [School]
}

private extension Array {
    var singleOrNil: Element? { count == 1 ? first : nil }
    func uniquedBy<Key: Hashable>(_ key: (Element) -> Key) -> [Element] {
        var seen = Set<Key>()
        return filter { seen.insert(key($0)).inserted }
    }
}
