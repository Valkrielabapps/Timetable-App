import Foundation
import SwiftUI

// Lesson plans: written or uploaded by a teacher, approved by an admin. The
// website's backend (app/routers/lesson_plans.py) does the work; a teacher
// gets only their own plans, an admin gets everyone's.

struct LessonPlanFile: Codable, Identifiable, Hashable {
    let id: Int
    let filename: String
    var contentType: String?
    var sizeBytes: Int?
}

struct LessonPlan: Codable, Identifiable, Hashable {
    let id: Int
    var teacherId: Int?
    var teacherName: String
    var title: String
    var dateFrom: String
    var dateTo: String
    var content: String?
    var status: String
    var reviewerComment: String?
    var reviewedByName: String?
    var reviewedAt: String?
    var files: [LessonPlanFile]
    var isMine: Bool?
}

struct LessonPlanRequest: Encodable {
    let title: String
    let dateFrom: String
    let dateTo: String
    let content: String
    var teacherId: Int?
}

struct LessonPlanUpdateRequest: Encodable {
    let title: String
    let dateFrom: String
    let dateTo: String
    let content: String
}

struct LessonPlanReviewRequest: Encodable {
    let decision: String
    var comment: String?
}

/// A document chosen from the phone, read and ready to send.
struct PickedDocument: Identifiable {
    let id = UUID()
    let name: String
    let mimeType: String
    let data: Data
}

/// The plain rules: what a status reads as, how a range is written, which documents are accepted.
enum LessonPlanRules {
    static let maxFiles = 5
    static let maxFileMB = 15
    static let fileTypes: Set<String> = ["pdf", "doc", "docx", "xls", "xlsx", "ppt", "pptx", "odt", "ods", "odp", "rtf", "txt", "csv", "png", "jpg", "jpeg"]

    static let submitted = "submitted"
    static let approved = "approved"
    static let changes = "changes_requested"

    static func statusLabel(_ status: String) -> String {
        switch status {
        case submitted: "Waiting for review"
        case approved: "Approved"
        case changes: "Changes asked for"
        default: status
        }
    }

    /// "Monday, 14 December 2026" for one day, "Mon 14 Dec to Fri 18 Dec" for a stretch.
    static func range(_ from: String, _ to: String) -> String {
        guard let start = from.apiDate else { return from }
        guard !to.isEmpty, to != from, let end = to.apiDate else {
            return start.formatted(date: .complete, time: .omitted)
        }
        let short = Date.FormatStyle().weekday(.abbreviated).day().month(.abbreviated)
        return "\(start.formatted(short)) to \(end.formatted(short))"
    }

    /// Monday to Friday of the week a day falls in.
    static func weekOf(_ day: String) -> (from: String, to: String) {
        guard let date = day.apiDate,
              let monday = Calendar.current.date(byAdding: .day, value: -date.rivelleWeekday, to: date),
              let friday = Calendar.current.date(byAdding: .day, value: 4, to: monday) else { return (day, day) }
        return (monday.apiDay, friday.apiDay)
    }

    static func size(_ bytes: Int) -> String {
        ByteCountFormatter.string(fromByteCount: Int64(bytes), countStyle: .file)
    }

    /// Why a document can't be attached, or nil if it can. `taken` = documents the plan already holds.
    static func fileProblem(name: String, size: Int, taken: Int) -> String? {
        let ext = (name as NSString).pathExtension.lowercased()
        if !fileTypes.contains(ext) { return "\(name): use Word, Excel, PowerPoint, PDF, a picture or a text file." }
        if size == 0 { return "\(name) is empty." }
        if size > maxFileMB * 1024 * 1024 { return "\(name) is over \(maxFileMB) MB." }
        if taken >= maxFiles { return "A lesson plan can have up to \(maxFiles) documents." }
        return nil
    }

    /// The form's own checks before anything is sent.
    static func problem(title: String, from: String, to: String, content: String, documents: Int) -> String? {
        if title.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty { return "Give the lesson plan a title." }
        if to < from { return "The plan can't end before it starts." }
        if content.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty && documents == 0 { return "Write the plan, or attach a document." }
        return nil
    }

    static func count(_ plans: [LessonPlan], status: String?) -> Int {
        plans.filter { status == nil || $0.status == status }.count
    }
}

/// One page's lesson plans: a teacher's own (`mine`), or everyone's for an
/// admin to review. Saving is several calls (the plan, then each document), so
/// a document that fails to upload doesn't lose the written plan.
@MainActor
final class LessonPlansModel: ObservableObject {
    @Published var plans: [LessonPlan]?
    @Published var busy = false
    /// Something to tell the person: a failure, or what to try again.
    @Published var message: String?

    private weak var store: AppStore?
    private var mine = true

    func bind(_ store: AppStore, mine: Bool) {
        self.store = store
        self.mine = mine
    }

    private var schoolId: Int? { store?.selectedSchool?.id }

    func load() async {
        guard let store, let id = schoolId else { return }
        do {
            let query = mine ? [URLQueryItem(name: "mine", value: "true")] : []
            plans = try await store.api.get("schools/\(id)/lesson-plans", query: query)
            message = nil
        } catch {
            fail(error)
            if plans == nil { plans = [] }
        }
    }

    private func fail(_ error: Error) {
        if let api = error as? RivelleAPIError, api.status == 401 { store?.signOut(); return }
        message = error.localizedDescription
    }

    /// Hands in a new plan (`plan == nil`) or changes one, taking off `removed`
    /// documents and uploading `adding`. True when the plan itself is saved.
    func save(
        plan: LessonPlan?, teacherId: Int?, title: String, from: String, to: String, content: String,
        removed: [LessonPlanFile], adding: [PickedDocument]
    ) async -> Bool {
        guard let store, let id = schoolId else { return false }
        busy = true
        message = nil
        defer { busy = false }
        let cleanTitle = title.trimmingCharacters(in: .whitespacesAndNewlines)
        do {
            let saved: LessonPlan
            if let plan {
                saved = try await store.api.patch(
                    "schools/\(id)/lesson-plans/\(plan.id)",
                    body: LessonPlanUpdateRequest(title: cleanTitle, dateFrom: from, dateTo: to, content: content))
            } else {
                saved = try await store.api.post(
                    "schools/\(id)/lesson-plans",
                    body: LessonPlanRequest(title: cleanTitle, dateFrom: from, dateTo: to, content: content, teacherId: teacherId))
            }
            for file in removed { try await store.api.delete("schools/\(id)/lesson-plans/\(saved.id)/files/\(file.id)") }
            var failed: [String] = []
            for document in adding {
                do {
                    let _: LessonPlanFile = try await store.api.upload(
                        "schools/\(id)/lesson-plans/\(saved.id)/files",
                        fileName: document.name, mimeType: document.mimeType, data: document.data)
                } catch {
                    failed.append("\(document.name) (\(error.localizedDescription))")
                }
            }
            await load()
            if !failed.isEmpty {
                message = "Your lesson plan is saved, but \(failed.joined(separator: "; ")) couldn't be uploaded. Open it and attach those again."
            }
            return true
        } catch {
            fail(error)
            return false
        }
    }

    func delete(_ plan: LessonPlan) async {
        guard let store, let id = schoolId else { return }
        do {
            try await store.api.delete("schools/\(id)/lesson-plans/\(plan.id)")
            plans?.removeAll { $0.id == plan.id }
            message = nil
        } catch {
            fail(error)
        }
    }

    /// An admin's verdict: "approve", or "request_changes" with a comment. True when it went through.
    func review(_ plan: LessonPlan, decision: String, comment: String) async -> Bool {
        guard let store, let id = schoolId else { return false }
        let note = comment.trimmingCharacters(in: .whitespacesAndNewlines)
        if decision == "request_changes" && note.isEmpty {
            message = "Say what needs to change, so the teacher knows."
            return false
        }
        busy = true
        message = nil
        defer { busy = false }
        do {
            let updated: LessonPlan = try await store.api.post(
                "schools/\(id)/lesson-plans/\(plan.id)/review",
                body: LessonPlanReviewRequest(decision: decision, comment: note.isEmpty ? nil : note))
            if let index = plans?.firstIndex(where: { $0.id == updated.id }) { plans?[index] = updated }
            return true
        } catch {
            fail(error)
            return false
        }
    }

    /// Downloads a document to a temporary file, ready to preview.
    func fetch(_ plan: LessonPlan, _ file: LessonPlanFile) async -> URL? {
        guard let store, let id = schoolId else { return nil }
        do {
            let data = try await store.api.download("schools/\(id)/lesson-plans/\(plan.id)/files/\(file.id)")
            let folder = FileManager.default.temporaryDirectory.appendingPathComponent("lesson-plans/\(file.id)", isDirectory: true)
            try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
            let name = (file.filename as NSString).lastPathComponent
            let url = folder.appendingPathComponent(name.isEmpty ? "document" : name)
            try data.write(to: url)
            return url
        } catch {
            fail(error)
            return nil
        }
    }
}
