import Foundation

struct User: Codable, Identifiable {
    let id: Int
    let email: String
    var name: String?
    var needsTerms: Bool
    var termsVersion: String
}

struct School: Codable, Identifiable, Hashable {
    let id: Int
    let name: String
    var role: String
    var institutionType: String?
    var isAdmin: Bool { role == "admin" }
}

struct Period: Codable, Identifiable, Hashable {
    let id: Int
    let dayOfWeek: Int
    let order: Int
    var label: String?
    var kind: String
    var isBreak: Bool
    var number: Int?

    var isLesson: Bool { kind == "lesson" && !isBreak }
    var shortName: String { number.map { "P\($0)" } ?? (label ?? "Break") }
}

struct ClassGroup: Codable, Identifiable, Hashable {
    let id: Int
    let grade: String?
    let name: String
    var label: String {
        let grade = grade?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
        return grade.isEmpty || name.lowercased().hasPrefix(grade.lowercased()) ? name : "\(grade) \(name)"
    }
}

struct Teacher: Codable, Identifiable, Hashable {
    let id: Int
    let name: String
    var email: String?
    var qualifiedSubjectIds: [Int]
    var unavailablePeriodIds: [Int]
}

struct TimetableSummary: Codable, Identifiable {
    let id: Int
    let status: String
    var isCurrent: Bool
    var versionNumber: Int?
    var name: String?
}

struct Timetable: Codable {
    let id: Int
    var entries: [TimetableEntry]
}

struct TimetableEntry: Codable, Identifiable {
    let id: Int
    let classGroupId: Int
    var classGroupName: String
    let subjectId: Int
    var subjectName: String
    var teacherId: Int?
    var teacherName: String?
    let periodId: Int
    let dayOfWeek: Int
    let order: Int
    var roomName: String?
    var electiveBlockName: String?
}

struct Absence: Codable {
    let teacherId: Int
    let periodIds: [Int]?
}

struct CoverChange: Codable, Hashable {
    let periodId: Int
    let absentTeacherId: Int
    var substituteId: Int?
    let classGroupId: Int
    var subjectId: Int?

    private enum CodingKeys: String, CodingKey {
        case periodId, absentTeacherId, substitutingTeacherId, classGroupId, subjectId
    }

    init(periodId: Int, absentTeacherId: Int, substituteId: Int?, classGroupId: Int, subjectId: Int?) {
        self.periodId = periodId
        self.absentTeacherId = absentTeacherId
        self.substituteId = substituteId
        self.classGroupId = classGroupId
        self.subjectId = subjectId
    }

    init(from decoder: Decoder) throws {
        let values = try decoder.container(keyedBy: CodingKeys.self)
        periodId = try values.decode(Int.self, forKey: .periodId)
        absentTeacherId = try values.decode(Int.self, forKey: .absentTeacherId)
        substituteId = try values.decodeIfPresent(Int.self, forKey: .substitutingTeacherId)
        classGroupId = try values.decode(Int.self, forKey: .classGroupId)
        subjectId = try values.decodeIfPresent(Int.self, forKey: .subjectId)
    }

    func encode(to encoder: Encoder) throws {
        var values = encoder.container(keyedBy: CodingKeys.self)
        try values.encode(periodId, forKey: .periodId)
        try values.encode(absentTeacherId, forKey: .absentTeacherId)
        try values.encodeIfPresent(substituteId, forKey: .substitutingTeacherId)
        try values.encode(classGroupId, forKey: .classGroupId)
        try values.encodeIfPresent(subjectId, forKey: .subjectId)
    }
}

struct CoverLog: Codable, Identifiable {
    let id: Int
    var date: String?
    var category: String?
    var absences: [Absence]?
    var changes: [CoverChange]
}

struct CoverRequest: Encodable {
    let date: String
    var category: String?
    let absences: [Absence]
    let changes: [CoverChange]
}

struct GradePart: Codable {
    let grade: String
    var category: String?
}

struct LeaveItem: Codable, Identifiable {
    let teacher: String
    var periods: [String]?
    var id: String { teacher }
}

struct SummaryRow: Codable, Identifiable {
    let period: String
    let classGroup: String
    var subject: String?
    let absentTeacher: String
    var substitute: String?
    var category: String?
    var categoryLabel: String
    var id: String { "\(period)-\(classGroup)-\(absentTeacher)" }
}

struct CoverSummary: Codable {
    var date: String
    var weekday: String
    var category: String?
    var categoryLabel: String
    var onLeave: [LeaveItem]
    var rows: [SummaryRow]
    var uncovered: Int
}

struct NotifyRequest: Encodable {
    let date: String
    var category: String?
    var everyone: Bool = false
}

struct NotifyResult: Codable {
    var emailConfigured: Bool
    var sent: [String]
    var noEmail: [String]
    var failed: [String]
    var reason: String?
    var error: String?
}

struct SchoolSnapshot: Codable {
    var periods: [Period]
    var teachers: [Teacher]
    var sections: [ClassGroup]
    var timetable: Timetable?
    var gradeParts: [String: String]
    var covers: [CoverLog]
}

struct Lesson: Identifiable, Hashable {
    let periodId: Int
    let order: Int
    let teacherId: Int
    let teacherName: String
    let subjectId: Int
    let subjectName: String
    let classGroupIds: [Int]
    let classGroupNames: [String]
    let category: String?
    var id: String { "\(periodId):\(teacherId):\(subjectId)" }
}

struct PersonChoice: Identifiable, Hashable {
    let id: Int
    let name: String
}

struct AwayTeacher: Identifiable {
    let teacher: Teacher
    let periods: [Period]
    var id: Int { teacher.id }
}

struct RankedGroup: Identifiable {
    let title: String
    let teachers: [Teacher]
    var id: String { title }
}

struct MyCoverItem: Identifiable, Hashable {
    let date: String
    let periodId: Int
    let periodLabel: String
    let order: Int
    let classGroup: String
    let subject: String
    let forTeacher: String
    var id: String { "\(date):\(periodId):\(classGroup):\(forTeacher)" }
}

struct AbsenceSelection {
    var allDay: Bool
    var periodIds: Set<Int>
    func isAway(_ periodId: Int) -> Bool { allDay || periodIds.contains(periodId) }
}

enum AppTab: Hashable {
    case menu, cover, settings
}

enum TimetableMode: String, CaseIterable, Identifiable {
    case mine, teachers, sections
    var id: String { rawValue }
    var title: String {
        switch self {
        case .mine: "My timetable"
        case .teachers: "Teachers' timetables"
        case .sections: "Class timetables"
        }
    }
}

enum SchoolPart: String, CaseIterable, Identifiable {
    case whole = "whole"
    case prePrimary = "pre_primary"
    case primary = "primary"
    case middle = "middle"
    case high = "high"

    var id: String { rawValue }
    var title: String {
        switch self {
        case .whole: "Whole school"
        case .prePrimary: "Pre-primary"
        case .primary: "Primary"
        case .middle: "Middle"
        case .high: "High school"
        }
    }
    var apiValue: String? { self == .whole ? nil : rawValue }
}

extension Date {
    var apiDay: String {
        let formatter = DateFormatter()
        formatter.locale = Locale(identifier: "en_US_POSIX")
        formatter.calendar = Calendar(identifier: .gregorian)
        formatter.timeZone = .current
        formatter.dateFormat = "yyyy-MM-dd"
        return formatter.string(from: self)
    }
    var rivelleWeekday: Int { (Calendar.current.component(.weekday, from: self) + 5) % 7 }
}

extension String {
    var apiDate: Date? {
        let f = DateFormatter()
        f.locale = Locale(identifier: "en_US_POSIX")
        f.timeZone = .current
        f.dateFormat = "yyyy-MM-dd"
        return f.date(from: self)
    }
}
