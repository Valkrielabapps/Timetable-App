import SwiftUI
import UserNotifications

@main
struct RivelleApp: App {
    @StateObject private var store = AppStore()
    @UIApplicationDelegateAdaptor(RivelleAppDelegate.self) private var appDelegate

    var body: some Scene {
        WindowGroup {
            RootView()
                .environmentObject(store)
                .preferredColorScheme(store.theme == "system" ? nil : store.theme == "dark" ? .dark : .light)
                .task { await store.start() }
        }
    }
}

struct RootView: View {
    @EnvironmentObject private var store: AppStore

    var body: some View {
        Group {
            if store.isStarting {
                ProgressView("Opening Rivelle…")
                    .frame(maxWidth: .infinity, maxHeight: .infinity)
            } else if store.user == nil {
                LoginView()
            } else if store.user?.needsTerms == true {
                TermsView()
            } else if store.selectedSchool == nil {
                SchoolPickerView()
            } else {
                MainShellView()
            }
        }
        .tint(.primary)
        .animation(.easeInOut(duration: 0.22), value: store.user?.id)
        .animation(.easeInOut(duration: 0.22), value: store.selectedSchool?.id)
    }
}

struct LoginView: View {
    @EnvironmentObject private var store: AppStore
    @State private var email = ""
    @State private var password = ""
    @State private var showingPasswordReset = false
    @Environment(\.openURL) private var openURL

    var body: some View {
        NavigationStack {
            ScrollView {
                VStack(alignment: .leading, spacing: 18) {
                    Spacer(minLength: 42)
                    // The "rivelle" wordmark (Assets: Wordmark, a template
                    // image, so it follows light and dark mode).
                    Image("Wordmark")
                        .renderingMode(.template)
                        .resizable()
                        .scaledToFit()
                        .frame(height: 36)
                        .foregroundStyle(.primary)
                        .accessibilityLabel("Rivelle")
                    Text("Sign in with your Rivelle account")
                        .font(.title3)
                        .foregroundStyle(.secondary)
                    VStack(spacing: 14) {
                        TextField("Email", text: $email)
                            .textContentType(.username)
                            .keyboardType(.emailAddress)
                            .textInputAutocapitalization(.never)
                            .autocorrectionDisabled()
                            .padding(14)
                            .background(.quaternary.opacity(0.55), in: RoundedRectangle(cornerRadius: 12))
                        SecureField("Password", text: $password)
                            .textContentType(.password)
                            .padding(14)
                            .background(.quaternary.opacity(0.55), in: RoundedRectangle(cornerRadius: 12))
                    }
                    if let message = store.errorMessage { ErrorBanner(message: message) }
                    Button {
                        Task { await store.signIn(email: email, password: password) }
                    } label: {
                        HStack {
                            if store.isBusy { ProgressView().tint(.white) }
                            Text(store.isBusy ? "Signing in…" : "Sign in")
                        }
                        .frame(maxWidth: .infinity)
                    }
                    .buttonStyle(RivellePrimaryButton())
                    .disabled(store.isBusy || email.trimmingCharacters(in: .whitespaces).isEmpty || password.isEmpty)
                    Button("Forgot password?") { showingPasswordReset = true }
                        .font(.footnote.weight(.medium))
                        .frame(maxWidth: .infinity, alignment: .trailing)
                    Text("New here? Ask your school administrator for an account or create one on rivelletimetables.com.")
                        .font(.footnote).foregroundStyle(.secondary)
                    Button("Open rivelletimetables.com") {
                        openURL(URL(string: "https://rivelletimetables.com")!)
                    }
                    .buttonStyle(RivelleSecondaryButton())
                    Spacer(minLength: 30)
                }
                .padding(.horizontal, 24)
                .frame(maxWidth: 520)
                .frame(maxWidth: .infinity)
            }
            .background(Color(uiColor: .systemBackground))
            .toolbar(.hidden, for: .navigationBar)
            .sheet(isPresented: $showingPasswordReset) { ForgotPasswordView() }
        }
    }
}

private struct ForgotPasswordView: View {
    @EnvironmentObject private var store: AppStore
    @Environment(\.dismiss) private var dismiss
    @State private var email = ""
    @State private var submitted = false
    @State private var busy = false
    @State private var error: String?

    var body: some View {
        NavigationStack {
            Form {
                Section {
                    Text("Enter the email address on your account. If an account exists, Rivelle will send a password reset link.")
                        .foregroundStyle(.secondary)
                    TextField("Email", text: $email)
                        .keyboardType(.emailAddress)
                        .textContentType(.emailAddress)
                        .textInputAutocapitalization(.never)
                        .autocorrectionDisabled()
                }
                if let error { Section { ErrorBanner(message: error) } }
                if submitted {
                    Section {
                        Label("If an account exists for that email, a reset link has been sent.", systemImage: "envelope.badge")
                    }
                } else {
                    Section {
                        Button {
                            Task { await submit() }
                        } label: {
                            HStack {
                                Spacer()
                                if busy { ProgressView().padding(.trailing, 6) }
                                Text(busy ? "Sending…" : "Send reset link")
                                Spacer()
                            }
                        }
                        .disabled(busy || email.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
                    }
                }
            }
            .navigationTitle("Reset password")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar { ToolbarItem(placement: .confirmationAction) { Button("Done") { dismiss() } } }
        }
    }

    private func submit() async {
        busy = true
        error = nil
        defer { busy = false }
        do {
            try await store.requestPasswordReset(email: email)
            submitted = true
        } catch { self.error = error.localizedDescription }
    }
}

struct TermsView: View {
    @EnvironmentObject private var store: AppStore
    @Environment(\.openURL) private var openURL
    @State private var accepted = false

    var body: some View {
        NavigationStack {
            ScrollView {
                VStack(alignment: .leading, spacing: 16) {
                    Text("Terms and conditions").font(.largeTitle.bold())
                    Text("Before you use Rivelle, please read and accept our Terms of Service and Privacy Policy. If they change, we’ll ask again.")
                        .foregroundStyle(.secondary)
                    Text("Open and review both documents before continuing. If you are accepting these terms on behalf of your school, make sure you are authorised to do so.")
                        .foregroundStyle(.secondary)
                    Button("Read the Terms of Service") { openURL(URL(string: "https://rivelletimetables.com/terms")!) }
                    Button("Read the Privacy Policy") { openURL(URL(string: "https://rivelletimetables.com/privacy")!) }
                    Toggle("I have read and agree to the Terms of Service and Privacy Policy", isOn: $accepted)
                        .font(.subheadline)
                    if let message = store.errorMessage { ErrorBanner(message: message) }
                    Button {
                        Task { await store.acceptTerms() }
                    } label: {
                        HStack {
                            if store.isBusy { ProgressView().tint(.white) }
                            Text("Continue")
                        }.frame(maxWidth: .infinity)
                    }
                    .buttonStyle(RivellePrimaryButton())
                    .disabled(!accepted || store.isBusy)
                    Button("Sign out", role: .destructive) { store.signOut() }
                }
                .padding(24)
                .frame(maxWidth: 640, alignment: .leading)
                .frame(maxWidth: .infinity)
            }
            .navigationTitle("Welcome to Rivelle")
        }
    }
}

struct SchoolPickerView: View {
    @EnvironmentObject private var store: AppStore
    @Environment(\.openURL) private var openURL

    var body: some View {
        NavigationStack {
            List {
                Section {
                    Text("Signed in as \(store.user?.email ?? "")")
                        .font(.subheadline)
                        .foregroundStyle(.secondary)
                }
                if store.schools.isEmpty {
                    EmptyStateView("No schools yet", systemImage: "building.2", description: Text("This account isn’t part of a school yet. Set one up on Rivelle or ask your school’s admin to invite you."))
                    Button("Open rivelletimetables.com") { openURL(URL(string: "https://rivelletimetables.com")!) }
                } else {
                    Section("Your schools") {
                        ForEach(store.schools) { school in
                            Button {
                                Task { await store.chooseSchool(school) }
                            } label: {
                                HStack(spacing: 14) {
                                    Image(systemName: "building.2.crop.circle")
                                        .font(.title2)
                                        .foregroundStyle(.primary)
                                    VStack(alignment: .leading, spacing: 4) {
                                        Text(school.name).font(.headline).foregroundStyle(.primary)
                                        Text(school.isAdmin ? "Admin" : "Viewer").font(.subheadline).foregroundStyle(.secondary)
                                    }
                                    Spacer()
                                    Image(systemName: "chevron.right").font(.footnote.weight(.semibold)).foregroundStyle(.tertiary)
                                }
                                .padding(.vertical, 6)
                            }
                        }
                    }
                }
                Section { Button("Sign out", role: .destructive) { store.signOut() } }
            }
            .navigationTitle("Choose a school")
            .overlay {
                if store.isBusy { ProgressView("Loading your schools…") }
            }
        }
    }
}

struct MainShellView: View {
    @EnvironmentObject private var store: AppStore
    @State private var tab: AppTab = .menu

    var body: some View {
        TabView(selection: $tab) {
            NavigationStack { MenuView() }
                .tabItem { Label("Menu", systemImage: "square.grid.2x2") }
                .tag(AppTab.menu)
            NavigationStack { CoverView() }
                .tabItem { Label("Substitution", systemImage: "person.2.badge.gearshape") }
                .tag(AppTab.cover)
            NavigationStack { SettingsView() }
                .tabItem { Label("Settings", systemImage: "gearshape") }
                .tag(AppTab.settings)
        }
        .overlay(alignment: .top) {
            if store.isOffline {
                Text("Offline · showing the last saved copy")
                    .font(.caption.weight(.medium))
                    .padding(.horizontal, 14).padding(.vertical, 7)
                    .background(.thinMaterial, in: Capsule())
                    .padding(.top, 4)
            }
        }
    }
}

struct MenuView: View {
    @EnvironmentObject private var store: AppStore
    @Environment(\.openURL) private var openURL
    private var greeting: String {
        store.user?.name?.split(separator: " ").first.map { "Hello, \($0)" } ?? "Menu"
    }

    var body: some View {
        List {
            Section {
                VStack(alignment: .leading, spacing: 4) {
                    Text(greeting).font(.title2.bold())
                    Text("Your school at a glance").foregroundStyle(.secondary)
                }
                .padding(.vertical, 8)
            }
            if store.isAdmin {
                NavigationLink {
                    CoverView()
                } label: {
                    MenuRow(icon: "person.crop.circle.badge.clock", title: "Make substitutions", detail: "Mark who’s away and choose cover", badge: "Admin")
                }
            }
            NavigationLink {
                MyCoverView()
            } label: {
                MenuRow(icon: "person.crop.circle.badge.checkmark", title: "My substitutions", detail: "Cover assigned to you")
            }
            NavigationLink(value: TimetableMode.mine) {
                MenuRow(icon: "person.crop.circle", title: "My timetable", detail: store.currentTeacher.map { "Your week, as \($0.name)" } ?? "Your own week")
            }
            NavigationLink(value: TimetableMode.teachers) {
                MenuRow(icon: "person.2", title: "Teachers’ timetables", detail: "View any teacher’s week")
            }
            NavigationLink(value: TimetableMode.sections) {
                MenuRow(icon: "rectangle.grid.1x2", title: "Class timetables", detail: "View any section’s week")
            }
            NavigationLink {
                MyLessonPlansView()
            } label: {
                MenuRow(icon: "doc.text", title: "Lesson plans", detail: "Write or upload your plan for the day or week")
            }
            if store.isAdmin {
                NavigationLink {
                    ReviewLessonPlansView()
                } label: {
                    MenuRow(icon: "checkmark.seal", title: "Review lesson plans", detail: "Read teachers’ plans, approve or ask for changes", badge: "Admin")
                }
            }
            Section {
                if let message = store.errorMessage { ErrorBanner(message: message) }
                if store.snapshot?.timetable == nil {
                    Text("No timetable yet. Generate one on rivelletimetables.com first.")
                        .font(.subheadline).foregroundStyle(.secondary)
                    Button("Open Rivelle website") { openURL(URL(string: "https://rivelletimetables.com")!) }
                }
            }
        }
        .navigationTitle(store.selectedSchool?.name ?? "Rivelle")
        .navigationDestination(for: TimetableMode.self) { mode in
            if mode == .sections {
                TimetableBrowserView(mode: .sections)
            } else {
                TimetableBrowserView(mode: mode)
            }
        }
        .toolbar {
            // .navigationBarTrailing rather than .topBarTrailing, which needs iOS 17.
            ToolbarItem(placement: .navigationBarTrailing) {
                Button { Task { await store.refresh() } } label: {
                    Image(systemName: store.isRefreshing ? "arrow.triangle.2.circlepath" : "arrow.clockwise")
                }
                .disabled(store.isRefreshing)
                .accessibilityLabel("Refresh school data")
            }
        }
        .refreshable { await store.refresh() }
    }
}

private struct MenuRow: View {
    let icon: String
    let title: String
    let detail: String
    var badge: String? = nil

    var body: some View {
        HStack(spacing: 14) {
            Image(systemName: icon).font(.title2).frame(width: 32).foregroundStyle(.primary)
            VStack(alignment: .leading, spacing: 4) {
                HStack {
                    Text(title).font(.headline)
                    if let badge { Text(badge).font(.caption2.weight(.semibold)).padding(.horizontal, 7).padding(.vertical, 3).background(.quaternary, in: Capsule()) }
                }
                Text(detail).font(.subheadline).foregroundStyle(.secondary)
            }
            .padding(.vertical, 6)
        }
    }
}

struct TimetableBrowserView: View {
    @EnvironmentObject private var store: AppStore
    let mode: TimetableMode
    @State private var chosenId: Int?
    @State private var selectedDay = Date().rivelleWeekday
    @State private var showWholeWeek = false

    private var data: SchoolSnapshot? { store.snapshot }
    private var timetable: Timetable? { data?.timetable }
    private var options: [PersonChoice] {
        guard let data, let timetable else { return [] }
        if mode == .mine {
            return store.currentTeacher.map { [PersonChoice(id: $0.id, name: $0.name)] } ?? []
        }
        if mode == .teachers {
            let ids = Set(timetable.entries.compactMap(\.teacherId))
            return data.teachers.filter { ids.contains($0.id) }.sorted { $0.name.localizedCaseInsensitiveCompare($1.name) == .orderedAscending }.map { PersonChoice(id: $0.id, name: $0.name) }
        }
        let ids = Set(timetable.entries.map(\.classGroupId))
        return data.sections.filter { ids.contains($0.id) }.sorted { $0.label.localizedStandardCompare($1.label) == .orderedAscending }.map { PersonChoice(id: $0.id, name: $0.label) }
    }

    private var days: [Int] { Array(Set(data?.periods.filter(\.isLesson).map(\.dayOfWeek) ?? [])).sorted() }
    private var activeId: Int? { mode == .mine ? store.currentTeacher?.id : (chosenId ?? options.first?.id) }

    var body: some View {
        Group {
            if timetable == nil {
                EmptyStateView("No timetable yet", systemImage: "calendar", description: Text("Generate one on rivelletimetables.com first."))
            } else if options.isEmpty {
                EmptyStateView(mode == .mine ? "Choose your teacher" : "No timetable entries", systemImage: "person.crop.circle", description: Text(mode == .mine ? "Choose yourself in Settings to view your timetable." : "There are no entries to show."))
            } else {
                timetableContent
            }
        }
        .navigationTitle(mode.title)
        .navigationBarTitleDisplayMode(.inline)
        .onAppear {
            if chosenId == nil { chosenId = options.first?.id }
            if !days.contains(selectedDay), let first = days.first { selectedDay = first }
        }
        // The one-value form of onChange: the two-value one needs iOS 17.
        .onChange(of: options.map(\.id)) { ids in if let first = ids.first, !ids.contains(chosenId ?? -1) { chosenId = first } }
        .onChange(of: days) { values in if !values.contains(selectedDay), let first = values.first { selectedDay = first } }
    }

    private var timetableContent: some View {
        VStack(spacing: 0) {
            if mode != .mine {
                Picker(mode == .teachers ? "Teacher" : "Section", selection: Binding(
                    get: { activeId ?? options.first!.id }, set: { chosenId = $0 }
                )) {
                    ForEach(options) { option in Text(option.name).tag(option.id) }
                }
                .pickerStyle(.menu)
                .padding(.horizontal)
            } else if let current = store.currentTeacher {
                HStack {
                    Text(current.name).font(.headline)
                    Spacer()
                    Picker("View", selection: $showWholeWeek) {
                        Text("Day").tag(false)
                        Text("Week").tag(true)
                    }.pickerStyle(.segmented).frame(width: 150)
                }
                .padding(.horizontal)
                .padding(.vertical, 8)
            }
            if mode == .mine && !showWholeWeek {
                ScrollView(.horizontal, showsIndicators: false) {
                    HStack(spacing: 8) {
                        ForEach(days, id: \.self) { day in
                            Button(String(dayNames[day].prefix(3))) { selectedDay = day }
                                .buttonStyle(ChoicePill(isSelected: selectedDay == day))
                        }
                    }.padding(.horizontal).padding(.vertical, 8)
                }
            }
            List {
                if mode == .mine && showWholeWeek {
                    ForEach(days, id: \.self) { day in
                        Section(dayNames[day]) { periodRows(day: day) }
                    }
                } else {
                    Section(mode == .mine ? dayNames[safe: selectedDay] ?? "Today" : "Week") {
                        ForEach(days.filter { mode != .mine || $0 == selectedDay }, id: \.self) { day in
                            if mode != .mine { Text(dayNames[day]).font(.headline).listRowSeparator(.hidden) }
                            periodRows(day: day)
                        }
                    }
                }
            }
            .listStyle(.insetGrouped)
        }
        .background(Color(uiColor: .systemGroupedBackground))
    }

    @ViewBuilder private func periodRows(day: Int) -> some View {
        let periods = (data?.periods ?? []).filter { $0.dayOfWeek == day }.sorted { $0.order < $1.order }
        ForEach(periods) { period in
            let entries = (timetable?.entries ?? []).filter { entry in
                entry.periodId == period.id && (mode == .sections ? entry.classGroupId == activeId : entry.teacherId == activeId)
            }
            if !period.isLesson {
                HStack { Text(period.label ?? "Break").font(.subheadline).foregroundStyle(.secondary); Spacer() }
                    .listRowBackground(Color(uiColor: .secondarySystemGroupedBackground))
            } else if entries.isEmpty {
                HStack(spacing: 14) {
                    PeriodLabel(period)
                    Text("Free").foregroundStyle(.secondary)
                }
            } else {
                HStack(alignment: .top, spacing: 14) {
                    PeriodLabel(period)
                    VStack(alignment: .leading, spacing: 4) {
                        if mode == .sections, let block = entries.first?.electiveBlockName, entries.count > 1 {
                            Text(block).font(.headline)
                            ForEach(entries) { entry in
                                Text("\(entry.subjectName) · \(entry.teacherName ?? "No teacher yet")")
                                    .font(.subheadline).foregroundStyle(.secondary)
                            }
                        } else if let entry = entries.first {
                            Text(entry.subjectName).font(.headline)
                            let detail = mode == .sections ? (entry.teacherName ?? "No teacher yet") : entries.map(\.classGroupName).uniqued().joined(separator: ", ")
                            Text([detail, entry.roomName].compactMap { $0 }.joined(separator: " · "))
                                .font(.subheadline).foregroundStyle(.secondary)
                        }
                    }
                }
                .padding(.vertical, 4)
            }
        }
    }
}

private struct PeriodLabel: View {
    let period: Period
    init(_ period: Period) { self.period = period }
    var body: some View {
        VStack(alignment: .leading, spacing: 2) {
            Text(period.shortName).font(.headline.monospacedDigit()).frame(width: 44, alignment: .leading)
            if let label = period.label, label != period.shortName, !label.localizedCaseInsensitiveContains("period") {
                Text(label).font(.caption2).foregroundStyle(.secondary).frame(width: 54, alignment: .leading)
            }
        }
    }
}

struct SettingsView: View {
    @EnvironmentObject private var store: AppStore
    @Environment(\.openURL) private var openURL
    @State private var notificationStatus: String?

    var body: some View {
        Form {
            Section("Theme") {
                Picker("Appearance", selection: Binding(get: { store.theme }, set: store.setTheme)) {
                    Text("Same as phone").tag("system")
                    Text("Light").tag("light")
                    Text("Dark").tag("dark")
                }
            }
            Section {
                Picker("Teacher", selection: Binding(
                    get: { store.currentTeacher?.id ?? 0 },
                    set: { store.setCurrentTeacher($0 == 0 ? nil : $0) }
                )) {
                    Text("Choose yourself").tag(0)
                    ForEach((store.snapshot?.teachers ?? []).sorted { $0.name < $1.name }) { teacher in
                        Text(teacher.name).tag(teacher.id)
                    }
                }
                if store.currentTeacher != nil && store.selectedTeachers[String(store.selectedSchool?.id ?? -1)] == nil {
                    Text("Matched to your account by email.").font(.footnote).foregroundStyle(.secondary)
                }
            } header: { Text("I am") } footer: { Text("My timetable and My substitutions use your teacher record.") }

            Section("Notifications") {
                Toggle("Tell me when I’m given cover", isOn: Binding(
                    get: { store.notifyCover },
                    set: { enabled in
                        if enabled { notificationPermission() }
                        else { store.setNotifyCover(false) }
                    }
                ))
                Text("Rivelle checks for new cover when you open or refresh the app. iOS does not check in the background yet.")
                    .font(.footnote).foregroundStyle(.secondary)
                if let notificationStatus { Text(notificationStatus).font(.footnote).foregroundStyle(.secondary) }
            }

            Section("Google Calendar") {
                Text("Substitution emails from your school include calendar invitations. Open one in your mail app to add it to your calendar.")
                if store.currentTeacher?.email == nil { Text("Ask your school to add your email to your teacher record so calendar invitations reach you.").font(.footnote).foregroundStyle(.secondary) }
                else { Text("Invitations go to \(store.currentTeacher?.email ?? "").").font(.footnote).foregroundStyle(.secondary) }
            }

            Section("Account") {
                LabeledContent("Signed in as", value: store.user?.email ?? "")
                LabeledContent("School", value: "\(store.selectedSchool?.name ?? "") · \(store.isAdmin ? "Admin" : "Viewer")")
                if store.schools.count > 1 {
                    Button("Switch school") { store.switchSchool() }
                }
                Button("Terms of Service") { openURL(URL(string: "https://rivelletimetables.com/terms")!) }
                Button("Privacy Policy") { openURL(URL(string: "https://rivelletimetables.com/privacy")!) }
                Button("Sign out", role: .destructive) { store.signOut() }
            }
        }
        .navigationTitle("Settings")
    }

    private func notificationPermission() {
        UNUserNotificationCenter.current().requestAuthorization(options: [.alert, .sound, .badge]) { granted, _ in
            Task { @MainActor in
                store.setNotifyCover(granted)
                notificationStatus = granted ? "Notifications are enabled. New cover will be checked the next time you open Rivelle." : "Notifications are off. You can enable them in iPhone Settings."
                if granted { Task { await store.refresh() } }
            }
        }
    }
}

/// An empty screen: an icon, a title, a line of explanation and any actions.
/// Apple's ContentUnavailableView on iOS 17 and later; the same layout drawn
/// here on iOS 16, so the app runs on older iPhones (an iPhone 8 stops at
/// iOS 16) and looks the same on newer ones.
struct EmptyStateView<Actions: View>: View {
    let title: String
    let systemImage: String
    let description: Text?
    let actions: Actions

    init(_ title: String, systemImage: String, description: Text? = nil, @ViewBuilder actions: () -> Actions) {
        self.title = title
        self.systemImage = systemImage
        self.description = description
        self.actions = actions()
    }

    var body: some View {
        if #available(iOS 17.0, *) {
            ContentUnavailableView {
                Label(title, systemImage: systemImage)
            } description: {
                if let description { description }
            } actions: {
                actions
            }
        } else {
            VStack(spacing: 10) {
                Image(systemName: systemImage)
                    .font(.system(size: 44))
                    .foregroundStyle(.secondary)
                    .padding(.bottom, 4)
                Text(title)
                    .font(.title3.bold())
                    .multilineTextAlignment(.center)
                if let description {
                    description
                        .font(.callout)
                        .foregroundStyle(.secondary)
                        .multilineTextAlignment(.center)
                }
                actions
                    .padding(.top, 6)
            }
            .padding(24)
            .frame(maxWidth: .infinity, maxHeight: .infinity)
        }
    }
}

extension EmptyStateView where Actions == EmptyView {
    init(_ title: String, systemImage: String, description: Text? = nil) {
        self.init(title, systemImage: systemImage, description: description) { EmptyView() }
    }
}

struct ErrorBanner: View {
    let message: String
    var body: some View {
        Label(message, systemImage: "exclamationmark.circle.fill")
            .font(.subheadline)
            .foregroundStyle(.red)
            .frame(maxWidth: .infinity, alignment: .leading)
            .padding(12)
            .background(.red.opacity(0.08), in: RoundedRectangle(cornerRadius: 10))
    }
}

struct RivellePrimaryButton: ButtonStyle {
    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .font(.headline)
            .foregroundStyle(.white)
            .padding(.vertical, 15)
            .padding(.horizontal, 18)
            .background(Color.black.opacity(configuration.isPressed ? 0.76 : 1), in: RoundedRectangle(cornerRadius: 12))
    }
}

struct RivelleSecondaryButton: ButtonStyle {
    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .font(.headline)
            .foregroundStyle(.primary)
            .padding(.vertical, 13)
            .frame(maxWidth: .infinity)
            .background(configuration.isPressed ? Color.gray.opacity(0.16) : Color.clear,
                        in: RoundedRectangle(cornerRadius: 12))
            .overlay(RoundedRectangle(cornerRadius: 12).stroke(Color.gray.opacity(0.35)))
    }
}

struct ChoicePill: ButtonStyle {
    var isSelected: Bool
    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .font(.subheadline.weight(.medium))
            .padding(.horizontal, 14).padding(.vertical, 9)
            .foregroundStyle(isSelected ? Color.white : Color.primary)
            .background(isSelected ? Color.black : Color(uiColor: .secondarySystemGroupedBackground), in: Capsule())
            .opacity(configuration.isPressed ? 0.8 : 1)
    }
}

let dayNames = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]

private extension Array where Element: Hashable {
    func uniqued() -> [Element] { Array(Set(self)) }
}

private extension Collection {
    subscript(safe index: Index) -> Element? { indices.contains(index) ? self[index] : nil }
}
