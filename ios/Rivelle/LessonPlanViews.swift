import QuickLook
import SwiftUI
import UniformTypeIdentifiers

enum PlanEditor: Identifiable {
    case new
    case edit(LessonPlan)

    var id: String {
        switch self {
        case .new: "new"
        case let .edit(plan): "edit-\(plan.id)"
        }
    }
}

private struct StatusBadge: View {
    let status: String
    var body: some View {
        let colors: (Color, Color) = switch status {
        case LessonPlanRules.approved: (Color.green.opacity(0.18), Color(red: 0.02, green: 0.37, blue: 0.27))
        case LessonPlanRules.changes: (Color.red.opacity(0.14), Color(red: 0.62, green: 0.07, blue: 0.22))
        default: (Color.orange.opacity(0.2), Color(red: 0.57, green: 0.25, blue: 0.05))
        }
        Text(LessonPlanRules.statusLabel(status))
            .font(.caption.weight(.semibold))
            .padding(.horizontal, 9).padding(.vertical, 3)
            .foregroundStyle(colors.1)
            .background(colors.0, in: Capsule())
    }
}

private struct LessonPlanRow: View {
    let plan: LessonPlan
    let showTeacher: Bool

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            HStack(alignment: .firstTextBaseline) {
                Text(plan.title).font(.headline)
                Spacer(minLength: 8)
                StatusBadge(status: plan.status)
            }
            Text(subtitle).font(.subheadline).foregroundStyle(.secondary)
            if plan.status == LessonPlanRules.changes, let comment = plan.reviewerComment, !comment.isEmpty {
                Text(comment).font(.subheadline).foregroundStyle(.red).lineLimit(2)
            }
        }
        .padding(.vertical, 4)
    }

    private var subtitle: String {
        var parts: [String] = []
        if showTeacher { parts.append(plan.teacherName) }
        parts.append(LessonPlanRules.range(plan.dateFrom, plan.dateTo))
        if !plan.files.isEmpty { parts.append("\(plan.files.count) document\(plan.files.count == 1 ? "" : "s")") }
        return parts.joined(separator: " · ")
    }
}

/// My lesson plans: hand one in for the day or the week - written in the app,
/// or as documents (Word, Excel, PDF...) - see whether it's been approved, read
/// what the admin asked to change, and change or remove it.
struct MyLessonPlansView: View {
    @EnvironmentObject private var store: AppStore
    @StateObject private var model = LessonPlansModel()
    @State private var editor: PlanEditor?

    var body: some View {
        Group {
            if store.currentTeacher == nil {
                EmptyStateView(
                    "Choose your teacher",
                    systemImage: "person.crop.circle",
                    description: Text("Select your teacher record in Settings, then hand in your lesson plans.")
                ) {
                    NavigationLink("Open Settings", destination: SettingsView())
                        .buttonStyle(RivelleSecondaryButton())
                        .padding(.horizontal, 32)
                }
            } else if let plans = model.plans {
                List {
                    if let message = model.message { Section { ErrorBanner(message: message) } }
                    if plans.isEmpty {
                        Section {
                            Text("You haven’t handed in a lesson plan yet. Tap + to write one or upload a document.")
                                .foregroundStyle(.secondary)
                        }
                    }
                    ForEach(plans) { plan in
                        NavigationLink {
                            LessonPlanDetailView(model: model, planId: plan.id, canEdit: true, canReview: false, teacherId: store.currentTeacher?.id)
                        } label: {
                            LessonPlanRow(plan: plan, showTeacher: false)
                        }
                        .swipeActions {
                            Button(role: .destructive) { Task { await model.delete(plan) } } label: { Label("Delete", systemImage: "trash") }
                        }
                    }
                }
                .listStyle(.insetGrouped)
            } else {
                ProgressView("Loading your lesson plans…")
            }
        }
        .navigationTitle("Lesson plans")
        .navigationBarTitleDisplayMode(.inline)
        .toolbar {
            ToolbarItem(placement: .navigationBarTrailing) {
                Button { editor = .new } label: { Image(systemName: "plus") }
                    .disabled(store.currentTeacher == nil)
                    .accessibilityLabel("New lesson plan")
            }
        }
        .task {
            model.bind(store, mine: true)
            await model.load()
        }
        .refreshable { await model.load() }
        .sheet(item: $editor) { editor in
            LessonPlanFormView(model: model, editor: editor, teacherId: store.currentTeacher?.id)
        }
    }
}

/// For a school's admins: every teacher's lesson plans, the ones waiting for
/// review first. Read a plan and its documents, then approve it or send it
/// back with a comment.
struct ReviewLessonPlansView: View {
    @EnvironmentObject private var store: AppStore
    @StateObject private var model = LessonPlansModel()
    @State private var filter = LessonPlanRules.submitted

    private var shown: [LessonPlan] {
        (model.plans ?? []).filter { filter == "all" || $0.status == filter }
    }

    var body: some View {
        Group {
            if !store.isAdmin {
                EmptyStateView("Admins only", systemImage: "lock", description: Text("Only a school’s admins can review lesson plans."))
            } else if let plans = model.plans {
                List {
                    Section {
                        Picker("Show", selection: $filter) {
                            Text("Waiting \(LessonPlanRules.count(plans, status: LessonPlanRules.submitted))").tag(LessonPlanRules.submitted)
                            Text("Changes \(LessonPlanRules.count(plans, status: LessonPlanRules.changes))").tag(LessonPlanRules.changes)
                            Text("Approved \(LessonPlanRules.count(plans, status: LessonPlanRules.approved))").tag(LessonPlanRules.approved)
                            Text("All \(plans.count)").tag("all")
                        }
                        .pickerStyle(.segmented)
                    }
                    if let message = model.message { Section { ErrorBanner(message: message) } }
                    if shown.isEmpty {
                        Section {
                            Text(plans.isEmpty ? "When teachers hand in lesson plans, they show here." : "Nothing here. Try another filter.")
                                .foregroundStyle(.secondary)
                        }
                    }
                    ForEach(shown) { plan in
                        NavigationLink {
                            LessonPlanDetailView(model: model, planId: plan.id, canEdit: false, canReview: true, teacherId: nil)
                        } label: {
                            LessonPlanRow(plan: plan, showTeacher: true)
                        }
                    }
                }
                .listStyle(.insetGrouped)
            } else {
                ProgressView("Loading lesson plans…")
            }
        }
        .navigationTitle("Review lesson plans")
        .navigationBarTitleDisplayMode(.inline)
        .task {
            model.bind(store, mine: false)
            if store.isAdmin { await model.load() }
        }
        .refreshable { await model.load() }
    }
}

/// One plan: what it says, its documents (tap to open), the reviewer's verdict,
/// and - for its author - Edit and Delete, or - for an admin - the review.
struct LessonPlanDetailView: View {
    @ObservedObject var model: LessonPlansModel
    let planId: Int
    let canEdit: Bool
    let canReview: Bool
    let teacherId: Int?

    @Environment(\.dismiss) private var dismiss
    @State private var editor: PlanEditor?
    @State private var comment = ""
    @State private var confirmingDelete = false
    @State private var preview: URL?

    private var plan: LessonPlan? { model.plans?.first { $0.id == planId } }

    var body: some View {
        Group {
            if let plan {
                List {
                    Section {
                        VStack(alignment: .leading, spacing: 6) {
                            Text(plan.title).font(.title3.bold())
                            Text("\(plan.teacherName) · \(LessonPlanRules.range(plan.dateFrom, plan.dateTo))")
                                .font(.subheadline).foregroundStyle(.secondary)
                            StatusBadge(status: plan.status)
                        }
                        .padding(.vertical, 4)
                    }
                    if let message = model.message { Section { ErrorBanner(message: message) } }
                    Section("Plan") {
                        if let content = plan.content, !content.isEmpty {
                            Text(content)
                        } else {
                            Text("No written plan, see the documents.").foregroundStyle(.secondary)
                        }
                    }
                    if !plan.files.isEmpty {
                        Section("Documents") {
                            ForEach(plan.files) { file in
                                Button {
                                    Task { preview = await model.fetch(plan, file) }
                                } label: {
                                    HStack {
                                        Image(systemName: "doc")
                                        VStack(alignment: .leading) {
                                            Text(file.filename).lineLimit(1)
                                            if let size = file.sizeBytes {
                                                Text(LessonPlanRules.size(size)).font(.caption).foregroundStyle(.secondary)
                                            }
                                        }
                                        Spacer()
                                        Text("Open").font(.subheadline).foregroundStyle(.secondary)
                                    }
                                }
                                .foregroundStyle(.primary)
                            }
                        }
                    }
                    if plan.reviewedAt != nil {
                        Section(plan.status == LessonPlanRules.approved ? "Approved" : "Changes asked for") {
                            if let name = plan.reviewedByName { Text("By \(name)").font(.subheadline).foregroundStyle(.secondary) }
                            if let note = plan.reviewerComment, !note.isEmpty { Text(note) }
                        }
                    }
                    if canReview {
                        Section("Your review") {
                            TextField("Comment for the teacher", text: $comment, axis: .vertical)
                                .lineLimit(2...6)
                            Button("Approve") {
                                Task { if await model.review(plan, decision: "approve", comment: comment) { dismiss() } }
                            }
                            .disabled(model.busy)
                            Button("Ask for changes") {
                                Task { if await model.review(plan, decision: "request_changes", comment: comment) { dismiss() } }
                            }
                            .disabled(model.busy)
                        }
                    }
                    if canEdit {
                        Section {
                            Button("Delete lesson plan", role: .destructive) { confirmingDelete = true }
                        }
                    }
                }
                .listStyle(.insetGrouped)
                .onAppear { if comment.isEmpty { comment = plan.reviewerComment ?? "" } }
            } else {
                EmptyStateView("Lesson plan not found", systemImage: "doc.questionmark")
            }
        }
        .navigationTitle("Lesson plan")
        .navigationBarTitleDisplayMode(.inline)
        .toolbar {
            ToolbarItem(placement: .navigationBarTrailing) {
                if canEdit, let plan {
                    Button("Edit") { editor = .edit(plan) }
                }
            }
        }
        .sheet(item: $editor) { editor in
            LessonPlanFormView(model: model, editor: editor, teacherId: teacherId)
        }
        .confirmationDialog("Delete this lesson plan?", isPresented: $confirmingDelete, titleVisibility: .visible) {
            Button("Delete", role: .destructive) {
                if let plan { Task { await model.delete(plan); dismiss() } }
            }
            Button("Keep it", role: .cancel) {}
        }
        .quickLookPreview($preview)
    }
}

/// The "new" and "edit" form: title, days, the written plan, and documents.
struct LessonPlanFormView: View {
    @Environment(\.dismiss) private var dismiss
    @ObservedObject var model: LessonPlansModel
    let editor: PlanEditor
    let teacherId: Int?

    @State private var title: String
    @State private var from: String
    @State private var to: String
    @State private var content: String
    @State private var kept: [LessonPlanFile]
    @State private var removed: [LessonPlanFile] = []
    @State private var adding: [PickedDocument] = []
    @State private var problem: String?
    @State private var importing = false

    init(model: LessonPlansModel, editor: PlanEditor, teacherId: Int?) {
        self.model = model
        self.editor = editor
        self.teacherId = teacherId
        let today = Date().apiDay
        switch editor {
        case .new:
            _title = State(initialValue: "")
            _from = State(initialValue: today)
            _to = State(initialValue: today)
            _content = State(initialValue: "")
            _kept = State(initialValue: [])
        case let .edit(plan):
            _title = State(initialValue: plan.title)
            _from = State(initialValue: plan.dateFrom)
            _to = State(initialValue: plan.dateTo)
            _content = State(initialValue: plan.content ?? "")
            _kept = State(initialValue: plan.files)
        }
    }

    private var existing: LessonPlan? {
        if case let .edit(plan) = editor { return plan }
        return nil
    }

    private var fromDate: Binding<Date> {
        Binding(
            get: { from.apiDate ?? Date() },
            set: { value in
                from = value.apiDay
                if to < from { to = from }
            }
        )
    }

    private var toDate: Binding<Date> {
        Binding(get: { to.apiDate ?? Date() }, set: { to = $0.apiDay })
    }

    var body: some View {
        NavigationStack {
            Form {
                Section("Title") {
                    TextField("e.g. Fractions, week 3", text: $title)
                }
                Section("Which days") {
                    HStack(spacing: 8) {
                        Button("Today") { from = Date().apiDay; to = from }
                            .buttonStyle(ChoicePill(isSelected: from == Date().apiDay && to == from))
                        Button("This week") {
                            let week = LessonPlanRules.weekOf(Date().apiDay)
                            from = week.from
                            to = week.to
                        }
                        .buttonStyle(ChoicePill(isSelected: from == LessonPlanRules.weekOf(Date().apiDay).from && to == LessonPlanRules.weekOf(Date().apiDay).to))
                    }
                    .listRowBackground(Color.clear)
                    DatePicker("From", selection: fromDate, displayedComponents: .date)
                    DatePicker("To", selection: toDate, in: (from.apiDate ?? Date())..., displayedComponents: .date)
                }
                Section("Write your plan") {
                    TextEditor(text: $content).frame(minHeight: 160)
                }
                Section {
                    ForEach(kept) { file in
                        documentRow(file.filename, detail: file.sizeBytes.map(LessonPlanRules.size) ?? "") {
                            kept.removeAll { $0.id == file.id }
                            removed.append(file)
                        }
                    }
                    ForEach(adding) { document in
                        documentRow(document.name, detail: "\(LessonPlanRules.size(document.data.count)) · to upload") {
                            adding.removeAll { $0.id == document.id }
                        }
                    }
                    Button("Attach documents") { importing = true }
                } header: {
                    Text("Or attach documents")
                } footer: {
                    Text("Word, Excel, PowerPoint, PDF, a picture or a text file. Up to \(LessonPlanRules.maxFiles) documents, \(LessonPlanRules.maxFileMB) MB each.")
                }
                if let problem { Section { ErrorBanner(message: problem) } }
            }
            .navigationTitle(existing == nil ? "New lesson plan" : "Change lesson plan")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button("Cancel") { dismiss() }.disabled(model.busy)
                }
                ToolbarItem(placement: .confirmationAction) {
                    if model.busy { ProgressView() } else { Button(existing == nil ? "Hand in" : "Save") { submit() } }
                }
            }
            .fileImporter(isPresented: $importing, allowedContentTypes: [.item], allowsMultipleSelection: true) { result in
                pick(result)
            }
        }
    }

    private func documentRow(_ name: String, detail: String, onRemove: @escaping () -> Void) -> some View {
        HStack {
            VStack(alignment: .leading, spacing: 2) {
                Text(name).lineLimit(1)
                if !detail.isEmpty { Text(detail).font(.caption).foregroundStyle(.secondary) }
            }
            Spacer()
            Button("Remove", role: .destructive, action: onRemove).buttonStyle(.borderless)
        }
    }

    private func submit() {
        let why = LessonPlanRules.problem(title: title, from: from, to: to, content: content, documents: kept.count + adding.count)
        problem = why
        guard why == nil else { return }
        Task {
            let saved = await model.save(
                plan: existing, teacherId: teacherId, title: title, from: from, to: to, content: content,
                removed: removed, adding: adding)
            if saved { dismiss() } else { problem = model.message }
        }
    }

    private func pick(_ result: Result<[URL], Error>) {
        guard case let .success(urls) = result else { return }
        var problems: [String] = []
        for url in urls {
            let scoped = url.startAccessingSecurityScopedResource()
            defer { if scoped { url.stopAccessingSecurityScopedResource() } }
            let name = url.lastPathComponent
            let taken = kept.count + adding.count
            let known = (try? url.resourceValues(forKeys: [.fileSizeKey]))?.fileSize ?? 1
            if let why = LessonPlanRules.fileProblem(name: name, size: max(known, 1), taken: taken) {
                problems.append(why)
                continue
            }
            guard let data = try? Data(contentsOf: url) else {
                problems.append("\(name) couldn’t be read.")
                continue
            }
            if let why = LessonPlanRules.fileProblem(name: name, size: data.count, taken: taken) {
                problems.append(why)
                continue
            }
            let mime = UTType(filenameExtension: url.pathExtension)?.preferredMIMEType ?? "application/octet-stream"
            adding.append(PickedDocument(name: name, mimeType: mime, data: data))
        }
        problem = problems.isEmpty ? nil : problems.joined(separator: " ")
    }
}
