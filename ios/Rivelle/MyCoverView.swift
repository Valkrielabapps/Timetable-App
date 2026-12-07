import SwiftUI

struct MyCoverView: View {
    @EnvironmentObject private var store: AppStore

    private var upcoming: [MyCoverItem] {
        store.myCover.filter { $0.date >= Date().apiDay }
    }

    private var dates: [String] {
        Array(Set(upcoming.map(\.date))).sorted()
    }

    var body: some View {
        Group {
            if store.currentTeacher == nil {
                ContentUnavailableView {
                    Label("Choose your teacher", systemImage: "person.crop.circle")
                } description: {
                    Text("Select your teacher record in Settings to see cover assigned to you.")
                } actions: {
                    NavigationLink("Open Settings", destination: SettingsView())
                        .buttonStyle(RivelleSecondaryButton())
                        .padding(.horizontal, 32)
                }
            } else if upcoming.isEmpty {
                ContentUnavailableView(
                    "No upcoming cover",
                    systemImage: "calendar",
                    description: Text("When your school assigns you a cover lesson, it will appear here.")
                )
            } else {
                List {
                    ForEach(dates, id: \.self) { day in
                        Section(dateTitle(day)) {
                            ForEach(upcoming.filter { $0.date == day }) { item in
                                HStack(alignment: .top, spacing: 14) {
                                    Text(item.periodLabel.isEmpty ? "P\(item.order)" : item.periodLabel)
                                        .font(.headline.monospacedDigit())
                                        .frame(minWidth: 48, alignment: .leading)
                                    VStack(alignment: .leading, spacing: 4) {
                                        Text([item.classGroup, item.subject].filter { !$0.isEmpty }.joined(separator: " · "))
                                            .font(.headline)
                                        if !item.forTeacher.isEmpty {
                                            Text("Covering for \(item.forTeacher)")
                                                .font(.subheadline)
                                                .foregroundStyle(.secondary)
                                        }
                                    }
                                }
                                .padding(.vertical, 4)
                            }
                        }
                    }
                }
                .listStyle(.insetGrouped)
            }
        }
        .navigationTitle("My substitutions")
        .navigationBarTitleDisplayMode(.inline)
        .refreshable { await store.refresh() }
    }

    private func dateTitle(_ value: String) -> String {
        guard let date = value.apiDate else { return value }
        if value == Date().apiDay { return "Today" }
        if value == Calendar.current.date(byAdding: .day, value: 1, to: Date())?.apiDay { return "Tomorrow" }
        return date.formatted(date: .complete, time: .omitted)
    }
}
