// talkies-calendar: the Mac's calendar events, read with EventKit, printed as JSON.
//
// Talkies names meetings after the calendar event they are, lists who was invited, and briefs
// the user before one starts (calendars.py). The Python that runs Talkies has no EventKit
// bindings, so this small helper reads the events, the way talkies-systap captures audio.
//
//   swiftc -O calendar.swift -o talkies-calendar
//   talkies-calendar status             {"status": ...} without asking
//   talkies-calendar request            asks for access (macOS's prompt), then {"status": ...}
//   talkies-calendar events FROM TO     {"status": ..., "events": [...]} between two Unix times
//
// status is authorized, undetermined, denied, restricted or write-only. Events are only read
// when it is authorized; "events" never asks. Each event:
//
//   {"id", "title", "start", "end" (Unix seconds), "all_day", "location", "url", "notes"
//    (at most 4000 characters), "calendar", "status" (confirmed, tentative, cancelled, none),
//    "recurring", "organizer", "declined" (the user said no), "attendees": [{"name", "email",
//    "status", "type" (person, room, resource, group, unknown), "me"}]}
//
// macOS asks the responsible app, Talkies, which launched this helper: the prompt names Talkies
// and shows its NSCalendarsFullAccessUsageDescription. Nothing is written to the calendar.
import EventKit
import Foundation

func emit(_ object: [String: Any]) -> Never {
    let data = (try? JSONSerialization.data(withJSONObject: object, options: [.sortedKeys])) ?? Data("{}".utf8)
    FileHandle.standardOutput.write(data)
    FileHandle.standardOutput.write(Data("\n".utf8))
    exit(0)
}

func authorization() -> String {
    let status = EKEventStore.authorizationStatus(for: .event)
    if #available(macOS 14.0, *) {
        switch status {
        case .fullAccess: return "authorized"
        case .writeOnly: return "write-only"
        default: break
        }
    }
    switch status {
    case .notDetermined: return "undetermined"
    case .restricted: return "restricted"
    case .denied: return "denied"
    case .authorized: return "authorized"
    default: return "denied"
    }
}

func request(_ store: EKEventStore) {
    var done = false
    let finish: (Bool, Error?) -> Void = { _, _ in DispatchQueue.main.async { done = true } }
    if #available(macOS 14.0, *) {
        store.requestFullAccessToEvents(completion: finish)
    } else {
        store.requestAccess(to: .event, completion: finish)
    }
    // The answer comes back on the main queue: run it until then (the prompt can stay open).
    while !done {
        _ = RunLoop.main.run(mode: .default, before: Date(timeIntervalSinceNow: 0.2))
    }
}

func participantStatus(_ status: EKParticipantStatus) -> String {
    switch status {
    case .accepted: return "accepted"
    case .declined: return "declined"
    case .tentative: return "tentative"
    case .pending: return "needs-action"
    case .delegated: return "delegated"
    default: return ""
    }
}

func participantType(_ type: EKParticipantType) -> String {
    switch type {
    case .person: return "person"
    case .room: return "room"
    case .resource: return "resource"
    case .group: return "group"
    default: return "unknown"
    }
}

func email(_ participant: EKParticipant) -> String {
    let url = participant.url.absoluteString
    if url.lowercased().hasPrefix("mailto:") {
        return String(url.dropFirst("mailto:".count)).removingPercentEncoding ?? ""
    }
    return ""
}

func eventStatus(_ status: EKEventStatus) -> String {
    switch status {
    case .confirmed: return "confirmed"
    case .tentative: return "tentative"
    case .canceled: return "cancelled"
    default: return "none"
    }
}

func describe(_ event: EKEvent) -> [String: Any] {
    let attendees: [[String: Any]] = (event.attendees ?? []).map { person in
        [
            "name": person.name ?? "",
            "email": email(person),
            "status": participantStatus(person.participantStatus),
            "type": participantType(person.participantType),
            "me": person.isCurrentUser,
        ]
    }
    let declined = (event.attendees ?? []).contains { $0.isCurrentUser && $0.participantStatus == .declined }
    return [
        "id": event.calendarItemExternalIdentifier ?? event.eventIdentifier ?? "",
        "title": event.title ?? "",
        "start": event.startDate.timeIntervalSince1970,
        "end": event.endDate.timeIntervalSince1970,
        "all_day": event.isAllDay,
        "location": event.location ?? "",
        "url": event.url?.absoluteString ?? "",
        "notes": String((event.notes ?? "").prefix(4000)),
        "calendar": event.calendar?.title ?? "",
        "status": eventStatus(event.status),
        "recurring": event.hasRecurrenceRules,
        "organizer": event.organizer?.name ?? "",
        "declined": declined,
        "attendees": attendees,
    ]
}

let arguments = Array(CommandLine.arguments.dropFirst())
let store = EKEventStore()
switch arguments.first ?? "" {
case "status":
    emit(["status": authorization()])
case "request":
    if authorization() == "undetermined" {
        request(store)
    }
    emit(["status": authorization()])
case "events":
    guard arguments.count == 3, let from = Double(arguments[1]), let to = Double(arguments[2]), to > from else {
        emit(["status": "error", "error": "usage: talkies-calendar events FROM TO"])
    }
    let status = authorization()
    guard status == "authorized" else { emit(["status": status, "events": []]) }
    let predicate = store.predicateForEvents(
        withStart: Date(timeIntervalSince1970: from), end: Date(timeIntervalSince1970: to), calendars: nil)
    let events = store.events(matching: predicate).sorted { $0.startDate < $1.startDate }
    emit(["status": status, "events": events.map(describe)])
default:
    FileHandle.standardError.write(Data("usage: talkies-calendar status | request | events FROM TO\n".utf8))
    exit(2)
}
