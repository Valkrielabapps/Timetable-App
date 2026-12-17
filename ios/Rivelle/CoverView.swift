import SwiftUI

struct CoverView: View {
    @EnvironmentObject private var store: AppStore
    @State private var date = Calendar.current.startOfDay(for: Date())
    @State private var part: SchoolPart = .whole
    @State private var absences: [Int: AbsenceSelection] = [:]
    @State private var substitutePicks: [String: Int] = [:]
    @State private var uncovered = Set<String>()
    @State private var showingAwaySheet = false
    @State private var lessonToAssign: Lesson?
    @State private var summary: CoverSummary?
    @State private var summaryError: String?
    @State private var isLoadingSummary = false
    @State private var busy: String?
    @State private var note: String?
    @State private var error: String?

    private var snapshot: SchoolSnapshot? { store.snapshot }
    private var dateString: String { date.apiDay }
    private var weekday: Int { date.rivelleWeekday }
    private var partOf: [Int: String] {
        Dictionary(uniqueKeysWithValues: (snapshot?.sections ?? []).compactMap { section -> (Int, String)? in
            guard let grade = section.grade, let category = snapshot?.gradeParts[grade] else { return nil }
            return (section.id, category)
        })
    }
    private var entries: [TimetableEntry] { snapshot?.timetable?.entries ?? [] }
    private var periodsById: [Int: Period] { Dictionary(uniqueKeysWithValues: (snapshot?.periods ?? []).map { ($0.id, $0) }) }
    private var teachersById: [Int: Teacher] { Dictionary(uniqueKeysWithValues: (snapshot?.teachers ?? []).map { ($0.id, $0) }) }
    private var lessons: [Lesson] {
        let onDay = entries.filter { entry in
            guard entry.dayOfWeek == weekday, entry.teacherId != nil else { return false }
            return part == .whole || partOf[entry.classGroupId] == part.rawValue
        }
        let groups = Dictionary(grouping: onDay) {
            GroupKey(periodId: $0.periodId, teacherId: $0.teacherId ?? -1, subjectId: $0.subjectId,
                     category: partOf[$0.classGroupId])
        }
        return groups.values.compactMap { rows in
            guard let first = rows.first, let teacherId = first.teacherId else { return nil }
            let sections = rows.uniquedBy(\.classGroupId)
            return Lesson(periodId: first.periodId, order: first.order, teacherId: teacherId,
                          teacherName: first.teacherName ?? teachersById[teacherId]?.name ?? "",
                          subjectId: first.subjectId, subjectName: first.subjectName,
                          classGroupIds: sections.map(\.classGroupId), classGroupNames: sections.map(\.classGroupName),
                          category: partOf[sections[0].classGroupId])
        }.sorted { ($0.order, $0.teacherName) < ($1.order, $1.teacherName) }
    }
    private var teachersToday: [AwayTeacher] {
        let byTeacher = Dictionary(grouping: lessons, by: \.teacherId)
        return byTeacher.compactMap { id, mine in
            guard let teacher = teachersById[id] else { return nil }
            let ps = mine.compactMap { periodsById[$0.periodId] }.uniquedBy(\.id).sorted { $0.order < $1.order }
            return AwayTeacher(teacher: teacher, periods: ps)
        }.sorted { $0.teacher.name.localizedCaseInsensitiveCompare($1.teacher.name) == .orderedAscending }
    }
    private var toCover: [Lesson] { lessons.filter { lesson in absences[lesson.teacherId]?.isAway(lesson.periodId) == true } }
    private var currentLog: CoverLog? {
        snapshot?.covers.first { $0.date == dateString && ($0.category ?? SchoolPart.whole.rawValue) == part.rawValue }
    }
    private var savedForPart: Bool { currentLog != nil }

    var body: some View {
        Group {
            if let timetable = snapshot?.timetable, !timetable.entries.isEmpty {
                if store.isAdmin { adminContent } else { viewerContent }
            } else {
                EmptyStateView("No timetable yet", systemImage: "calendar", description: Text("Cover needs the school’s timetable. Generate one on rivelletimetables.com first."))
            }
        }
        .navigationTitle("Substitution")
        .navigationBarTitleDisplayMode(.inline)
        .task(id: selectionKey) { loadSavedSelection() }
        .sheet(isPresented: $showingAwaySheet) {
            AwaySelectionSheet(teachers: teachersToday, selected: absences) { absences = $0 }
                .presentationDetents([.medium, .large])
        }
        .sheet(item: $lessonToAssign) { lesson in
            SubstituteSelectionSheet(lesson: lesson, choices: ranked(for: lesson), selectedId: substitutePicks[lesson.id]) { id in
                substitutePicks.removeValue(forKey: lesson.id)
                uncovered.remove(lesson.id)
                if let id { substitutePicks[lesson.id] = id }
                else { uncovered.insert(lesson.id) }
            }
            .presentationDetents([.medium, .large])
        }
    }

    private var adminContent: some View {
        List {
            Section {
                HStack {
                    Button { moveDate(-1) } label: { Image(systemName: "chevron.left") }
                    Spacer()
                    VStack(spacing: 3) {
                        Text(date.formatted(.dateTime.weekday(.wide).day().month(.abbreviated))).font(.headline)
                        if dateString == Date().apiDay { Text("Today").font(.caption).foregroundStyle(.secondary) }
                    }
                    Spacer()
                    Button { moveDate(1) } label: { Image(systemName: "chevron.right") }
                }
                if dateString != Date().apiDay {
                    HStack { Spacer(); Button("Back to today") { date = Calendar.current.startOfDay(for: Date()) }; Spacer() }
                }
            }

            Section("Which part of the school?") {
                Picker("School part", selection: $part) {
                    ForEach(SchoolPart.allCases) { option in Text(option.title).tag(option) }
                }
                .pickerStyle(.menu)
            }

            Section {
                if teachersToday.isEmpty {
                    Text("No lessons in \(part.title.lowercased()) this day. Pick another day or school part.")
                        .foregroundStyle(.secondary)
                } else {
                    if absences.isEmpty { Text("Nobody marked away yet.").foregroundStyle(.secondary) }
                    ForEach(teachersToday) { item in
                        let teacher = item.teacher
                        if let selection = absences[teacher.id] {
                            HStack {
                                Label(teacher.name, systemImage: "person.fill")
                                Spacer()
                                Text(selection.allDay ? "All day" : "Some periods")
                                    .font(.caption).foregroundStyle(.secondary)
                            }
                        }
                    }
                    // A label rather than Button(_:systemImage:), which needs iOS 17.
                    Button {
                        showingAwaySheet = true
                    } label: {
                        Label(absences.isEmpty ? "Mark teachers away" : "Change who’s away", systemImage: "person.badge.minus")
                    }
                    .buttonStyle(.borderless)
                }
            } header: { Text("Who’s away?") }

            if !toCover.isEmpty {
                Section("Substitutes · \(toCover.count) \(toCover.count == 1 ? "lesson" : "lessons")") {
                    ForEach(toCover) { lesson in
                        Button { lessonToAssign = lesson } label: { coverLessonRow(lesson) }
                            .buttonStyle(.plain)
                    }
                }
            } else if !absences.isEmpty {
                Section { Text("No lessons need cover for the periods chosen.").foregroundStyle(.secondary) }
            }

            Section {
                if let error { ErrorBanner(message: error) }
                if let note { Text(note).font(.footnote).foregroundStyle(.secondary) }
                Button {
                    Task { await saveCover() }
                } label: {
                    HStack { Spacer(); if busy == "save" { ProgressView().padding(.trailing, 6) }; Text(busy == "save" ? "Saving…" : "Save cover for \(part.title.lowercased())"); Spacer() }
                }
                .buttonStyle(RivellePrimaryButton())
                .disabled(busy != nil || (absences.isEmpty && !savedForPart))
                if savedForPart {
                    Button {
                        Task { await sendEmail() }
                    } label: {
                        HStack { Spacer(); if busy == "email" { ProgressView().padding(.trailing, 6) }; Text(busy == "email" ? "Sending…" : "Email teachers their cover"); Spacer() }
                    }
                    .buttonStyle(RivelleSecondaryButton())
                    .disabled(busy != nil)
                    ShareLink(item: shareText) { Label("Share cover summary", systemImage: "square.and.arrow.up") }
                        .frame(maxWidth: .infinity, alignment: .center)
                }
            }

            if let summary { SummarySection(summary: summary) }
        }
        .listStyle(.insetGrouped)
        .refreshable { await store.refresh(); loadSavedSelection() }
    }

    private var viewerContent: some View {
        List {
            Section {
                HStack {
                    Button { moveDate(-1) } label: { Image(systemName: "chevron.left") }
                    Spacer()
                    Text(date.formatted(.dateTime.weekday(.wide).day().month(.abbreviated))).font(.headline)
                    Spacer()
                    Button { moveDate(1) } label: { Image(systemName: "chevron.right") }
                }
                Picker("School part", selection: $part) {
                    ForEach(SchoolPart.allCases) { option in Text(option.title).tag(option) }
                }.pickerStyle(.menu)
            }
            if let summary {
                SummarySection(summary: summary)
            } else if isLoadingSummary {
                ProgressView("Loading cover summary…")
            } else if store.isOffline {
                EmptyStateView("Summary unavailable offline", systemImage: "wifi.slash", description: Text("Connect to the internet to load this day’s cover summary. Your saved timetable remains available."))
            } else if let summaryError {
                ErrorBanner(message: summaryError)
            } else {
                EmptyStateView("No cover arranged", systemImage: "person.2", description: Text("There’s no cover summary for this date and school part."))
            }
        }
        .task(id: selectionKey) { await loadSummary() }
        .refreshable { await loadSummary() }
    }

    private var selectionKey: String { "\(dateString)-\(part.rawValue)-\(store.selectedSchool?.id ?? 0)" }

    @ViewBuilder private func coverLessonRow(_ lesson: Lesson) -> some View {
        let period = periodsById[lesson.periodId]?.shortName ?? ""
        let picked = substitutePicks[lesson.id].flatMap { teachersById[$0]?.name }
        VStack(alignment: .leading, spacing: 6) {
            Text("\(period) · \(lesson.classGroupNames.joined(separator: ", ")) · \(lesson.subjectName)")
                .font(.headline).foregroundStyle(.primary)
            Text("\(lesson.teacherName) is away").font(.subheadline).foregroundStyle(.secondary)
            HStack(spacing: 6) {
                Image(systemName: picked == nil ? "exclamationmark.circle" : "checkmark.circle.fill")
                Text(picked.map { "Covered by \($0)" } ?? (uncovered.contains(lesson.id) ? "Leave it uncovered" : "Choose a substitute"))
                Image(systemName: "chevron.down").font(.caption.weight(.semibold))
            }
            .font(.subheadline.weight(.medium))
            .foregroundStyle(picked == nil ? Color.orange : Color.green)
            .padding(.top, 2)
        }
        .padding(.vertical, 5)
        .contentShape(Rectangle())
    }

    private func moveDate(_ offset: Int) {
        date = Calendar.current.date(byAdding: .day, value: offset, to: date) ?? date
    }

    private func loadSavedSelection() {
        guard store.isAdmin else { return }
        absences = [:]
        substitutePicks = [:]
        uncovered = []
        note = nil
        guard let log = currentLog else {
            summary = nil
            Task { await loadSummary() }
            return
        }
        if let saved = log.absences {
            for item in saved {
                if let ids = item.periodIds { absences[item.teacherId] = AbsenceSelection(allDay: false, periodIds: Set(ids)) }
                else { absences[item.teacherId] = AbsenceSelection(allDay: true, periodIds: []) }
            }
        } else {
            let byTeacher = Dictionary(grouping: log.changes, by: \.absentTeacherId)
            for (id, changes) in byTeacher { absences[id] = AbsenceSelection(allDay: false, periodIds: Set(changes.map(\.periodId))) }
        }
        for lesson in lessons {
            if let saved = log.changes.first(where: { $0.periodId == lesson.periodId && $0.absentTeacherId == lesson.teacherId && lesson.classGroupIds.contains($0.classGroupId) }) {
                if let id = saved.substituteId { substitutePicks[lesson.id] = id } else { uncovered.insert(lesson.id) }
            }
        }
        Task { await loadSummary() }
    }

    private func ranked(for lesson: Lesson) -> [RankedGroup] {
        guard let snapshot else { return [] }
        let allEntries = snapshot.timetable?.entries ?? []
        let load = Dictionary(grouping: allEntries.compactMap { entry -> (Int, Int)? in entry.teacherId.map { ($0, entry.periodId) } }, by: { $0.0 })
            .mapValues { Set($0.map { $0.1 }).count }
        let parts = Dictionary(grouping: allEntries.compactMap { entry -> (Int, String?)? in
            guard let teacher = entry.teacherId else { return nil }
            return (teacher, partOf[entry.classGroupId])
        }, by: { $0.0 }).mapValues { Set($0.map { $0.1 }) }
        let ownBusy = Set(allEntries.filter { $0.periodId == lesson.periodId }.compactMap(\.teacherId))
        let assigned = Set(toCover.filter { $0.periodId == lesson.periodId && $0.id != lesson.id }.compactMap { substitutePicks[$0.id] })
        let otherLogs = (snapshot.covers).filter { $0.date == dateString && ($0.category ?? "whole") != part.rawValue }
        let elsewhereTaken = Set(otherLogs.flatMap(\.changes).filter { $0.periodId == lesson.periodId }.compactMap(\.substituteId))
        let elsewhereAway = Dictionary(grouping: otherLogs.flatMap { log -> [(Int, Int?)] in
            (log.absences ?? []).flatMap { absence in (absence.periodIds ?? snapshot.periods.map(\.id)).map { (absence.teacherId, $0) } }
        }, by: { $0.0 }).mapValues { Set($0.compactMap { $0.1 }) }
        let free = snapshot.teachers.filter { teacher in
            !ownBusy.contains(teacher.id) && !assigned.contains(teacher.id) && !elsewhereTaken.contains(teacher.id) &&
                !teacher.unavailablePeriodIds.contains(lesson.periodId) && absences[teacher.id]?.isAway(lesson.periodId) != true &&
                !(elsewhereAway[teacher.id]?.contains(lesson.periodId) ?? false)
        }.sorted { (load[$0.id] ?? 0, $0.name) < (load[$1.id] ?? 0, $1.name) }
        let samePart = free.filter { parts[$0.id]?.contains(lesson.category) == true }
        let suggested = samePart.filter { $0.qualifiedSubjectIds.contains(lesson.subjectId) }
        let sameBuilding = samePart.filter { !$0.qualifiedSubjectIds.contains(lesson.subjectId) }
        let elsewhere = free.filter { parts[$0.id]?.contains(lesson.category) != true }
        return [("Suggested · free, teaches \(lesson.subjectName), in this part", suggested), ("Free in this part", sameBuilding), ("Free in another part", elsewhere)]
            .filter { !$0.1.isEmpty }
            .map { RankedGroup(title: $0.0, teachers: $0.1) }
    }

    private func saveCover() async {
        busy = "save"; error = nil; note = nil
        let savedAbsences = absences.keys.sorted().compactMap { id -> Absence? in
            guard let selection = absences[id], selection.allDay || !selection.periodIds.isEmpty else { return nil }
            return Absence(teacherId: id, periodIds: selection.allDay ? nil : selection.periodIds.sorted())
        }
        let changes = lessons.flatMap { lesson in
            lesson.classGroupIds.map { classId in
                CoverChange(periodId: lesson.periodId, absentTeacherId: lesson.teacherId,
                            substituteId: absences[lesson.teacherId]?.isAway(lesson.periodId) == true ? substitutePicks[lesson.id] : nil,
                            classGroupId: classId, subjectId: lesson.subjectId)
            }
        }
        do {
            try await store.saveCover(CoverRequest(date: dateString, category: part.apiValue, absences: savedAbsences, changes: changes))
            note = "Cover saved for \(part.title.lowercased())."
            await loadSummary()
        } catch { self.error = error.localizedDescription }
        busy = nil
    }

    private func sendEmail() async {
        busy = "email"; error = nil; note = nil
        do {
            let result = try await store.emailCover(date: dateString, category: part.apiValue)
            if let reason = result.reason ?? result.error { note = reason }
            else { note = "Sent to \(result.sent.count) teachers. \(result.noEmail.count) have no email address." }
        } catch { self.error = error.localizedDescription }
        busy = nil
    }

    private func loadSummary() async {
        isLoadingSummary = true
        defer { isLoadingSummary = false }
        do {
            summary = try await store.summary(date: dateString, category: part.apiValue)
            summaryError = nil
        } catch {
            summary = nil
            summaryError = error.localizedDescription
        }
    }

    private var shareText: String {
        guard let summary else { return "Rivelle substitution summary" }
        var lines = ["Substitutions · \(summary.date.apiDate?.formatted(date: .long, time: .omitted) ?? summary.date)", summary.categoryLabel]
        if !summary.onLeave.isEmpty { lines.append("Away: " + summary.onLeave.map { "\($0.teacher) (\($0.periods?.joined(separator: ", ") ?? "whole day"))" }.joined(separator: ", ")) }
        lines += summary.rows.map { "\($0.period) · \($0.classGroup) · \($0.subject ?? "Lesson"): \($0.absentTeacher) → \($0.substitute ?? "NOT COVERED")" }
        if summary.uncovered > 0 { lines.append("\(summary.uncovered) periods still need cover.") }
        return lines.joined(separator: "\n")
    }
}

private struct GroupKey: Hashable {
    let periodId: Int
    let teacherId: Int
    let subjectId: Int
    let category: String?
}

private struct AwaySelectionSheet: View {
    @Environment(\.dismiss) private var dismiss
    let teachers: [AwayTeacher]
    let selected: [Int: AbsenceSelection]
    let onSave: ([Int: AbsenceSelection]) -> Void
    @State private var draft: [Int: AbsenceSelection]

    init(teachers: [AwayTeacher], selected: [Int: AbsenceSelection], onSave: @escaping ([Int: AbsenceSelection]) -> Void) {
        self.teachers = teachers
        self.selected = selected
        self.onSave = onSave
        _draft = State(initialValue: selected)
    }

    var body: some View {
        NavigationStack {
            List {
                ForEach(teachers) { item in
                    let teacher = item.teacher
                    let periods = item.periods
                    Section {
                        Toggle(teacher.name, isOn: Binding(
                            get: { draft[teacher.id] != nil },
                            set: { on in
                                if on { draft[teacher.id] = AbsenceSelection(allDay: true, periodIds: []) }
                                else { draft.removeValue(forKey: teacher.id) }
                            }
                        ))
                        if draft[teacher.id] != nil {
                            Toggle("Away all day", isOn: Binding(
                                get: { draft[teacher.id]?.allDay ?? true },
                                set: { allDay in
                                    if allDay { draft[teacher.id] = AbsenceSelection(allDay: true, periodIds: []) }
                                    else { draft[teacher.id] = AbsenceSelection(allDay: false, periodIds: []) }
                                }
                            ))
                            if draft[teacher.id]?.allDay == false {
                                ForEach(periods) { period in
                                    Toggle("\(period.shortName) · \(period.label ?? "")", isOn: Binding(
                                        get: { draft[teacher.id]?.periodIds.contains(period.id) == true },
                                        set: { isOn in
                                            var value = draft[teacher.id] ?? AbsenceSelection(allDay: false, periodIds: [])
                                            value.allDay = false
                                            if isOn { value.periodIds.insert(period.id) } else { value.periodIds.remove(period.id) }
                                            draft[teacher.id] = value
                                        }
                                    ))
                                }
                            }
                        }
                    }
                }
            }
            .navigationTitle("Who’s away?")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) { Button("Cancel") { dismiss() } }
                ToolbarItem(placement: .confirmationAction) { Button("Done") { onSave(draft); dismiss() } }
            }
        }
    }
}

private struct SubstituteSelectionSheet: View {
    @Environment(\.dismiss) private var dismiss
    let lesson: Lesson
    let choices: [RankedGroup]
    let selectedId: Int?
    let onSelect: (Int?) -> Void

    var body: some View {
        NavigationStack {
            List {
                Section {
                    Text("\(lesson.subjectName) · \(lesson.classGroupNames.joined(separator: ", "))")
                    Text("\(lesson.teacherName) is away").font(.subheadline).foregroundStyle(.secondary)
                }
                ForEach(choices) { group in
                    Section(group.title) {
                        ForEach(group.teachers) { teacher in
                            Button {
                                onSelect(teacher.id)
                                dismiss()
                            } label: {
                                HStack {
                                    Text(teacher.name).foregroundStyle(.primary)
                                    Spacer()
                                    if selectedId == teacher.id { Image(systemName: "checkmark").foregroundStyle(.primary) }
                                }
                            }
                        }
                    }
                }
                Section {
                    Button("Leave it uncovered", role: .destructive) { onSelect(nil); dismiss() }
                }
            }
            .navigationTitle("Choose a substitute")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar { ToolbarItem(placement: .cancellationAction) { Button("Done") { dismiss() } } }
        }
    }
}

private struct SummarySection: View {
    let summary: CoverSummary
    var body: some View {
        Section("Saved cover · \(summary.categoryLabel)") {
            if !summary.onLeave.isEmpty {
                VStack(alignment: .leading, spacing: 4) {
                    Text("On leave").font(.subheadline.weight(.semibold))
                    Text(summary.onLeave.map { "\($0.teacher) (\($0.periods?.joined(separator: ", ") ?? "whole day"))" }.joined(separator: ", "))
                        .font(.subheadline).foregroundStyle(.secondary)
                }
            }
            if summary.rows.isEmpty { Text("No cover arranged for this day.").foregroundStyle(.secondary) }
            ForEach(summary.rows) { row in
                VStack(alignment: .leading, spacing: 4) {
                    Text([row.period, row.classGroup, row.subject].compactMap { $0 }.joined(separator: " · ")).font(.headline)
                    Text("\(row.absentTeacher) → \(row.substitute ?? "Not covered")").font(.subheadline)
                        .foregroundStyle(row.substitute == nil ? .orange : .secondary)
                }
                .padding(.vertical, 3)
            }
            if summary.uncovered > 0 {
                Label("\(summary.uncovered) periods still need cover", systemImage: "exclamationmark.triangle.fill")
                    .foregroundStyle(.orange)
            }
        }
    }
}

private extension Array {
    func uniquedBy<Key: Hashable>(_ key: (Element) -> Key) -> [Element] {
        var seen = Set<Key>()
        return filter { seen.insert(key($0)).inserted }
    }
}
