import AppKit
import ApplicationServices
import Carbon.HIToolbox

struct SendFailure: LocalizedError {
    let errorDescription: String?
    init(_ message: String) { errorDescription = message }
}

struct Target {
    let pid: pid_t
    let windowID: CGWindowID
    let title: String
    let bounds: CGRect
    let composer: CGPoint
    let button: CGPoint

    func verify(active: Bool = true) throws {
        if active && NSWorkspace.shared.frontmostApplication?.processIdentifier != pid {
            throw SendFailure("The intended application is not frontmost.")
        }
        let windows = CGWindowListCopyWindowInfo(.optionOnScreenOnly, kCGNullWindowID)
            as? [[String: Any]] ?? []
        func windowBounds(_ row: [String: Any]) -> CGRect? {
            guard let values = row[kCGWindowBounds as String] as? [String: Any] else { return nil }
            return CGRect(dictionaryRepresentation: values as CFDictionary)
        }
        let ordinary = windows.filter { ($0[kCGWindowLayer as String] as? Int) == 0 }
        guard let exact = ordinary.first(where: {
            ($0[kCGWindowNumber as String] as? CGWindowID) == windowID
                && ($0[kCGWindowOwnerPID as String] as? pid_t) == pid
        }), windowBounds(exact) == bounds else {
            throw SendFailure("The intended window moved, resized, or disappeared.")
        }
        for point in [composer, button] {
            guard bounds.contains(point) else {
                throw SendFailure("A calibrated point is outside the intended window.")
            }
            if active {
                let top = windows.first(where: { row in
                    let layer = row[kCGWindowLayer as String] as? Int ?? -1
                    let owner = row[kCGWindowOwnerPID as String] as? pid_t
                    let alpha = row[kCGWindowAlpha as String] as? Double ?? 1
                    return alpha > 0 && (layer == 0 || (layer > 0 && owner == pid))
                        && windowBounds(row)?.contains(point) == true
                })
                guard (top?[kCGWindowNumber as String] as? CGWindowID) == windowID else {
                    throw SendFailure("Another window covers a calibrated point.")
                }
            }
        }
        if windows.contains(where: {
            ($0[kCGWindowOwnerPID as String] as? pid_t) == pid
                && ($0[kCGWindowLayer as String] as? Int) == 27
        }) {
            throw SendFailure("The target application has an open screenshot overlay.")
        }

        let app = AXUIElementCreateApplication(pid)
        var value: CFTypeRef?
        guard AXUIElementCopyAttributeValue(app, kAXFocusedWindowAttribute as CFString, &value) == .success,
              let value, CFGetTypeID(value) == AXUIElementGetTypeID() else {
            throw SendFailure("The intended focused window could not be verified.")
        }
        let focused = value as! AXUIElement
        var focusedTitle: CFTypeRef?
        guard AXUIElementCopyAttributeValue(focused, kAXTitleAttribute as CFString, &focusedTitle) == .success,
              (focusedTitle as? String) == title else {
            throw SendFailure("The focused window title does not match the target.")
        }
    }
}

final class Input {
    let source = CGEventSource(stateID: .hidSystemState)
    private static let pointerEvents: [CGEventType] = [
        .mouseMoved, .leftMouseDragged, .rightMouseDragged, .otherMouseDragged,
    ]
    private var pointerCounts = Input.readPointerCounts()

    private static func readPointerCounts() -> [UInt32] {
        pointerEvents.map { CGEventSource.counterForEventType(.hidSystemState, eventType: $0) }
    }

    func capturePointer() {
        pointerCounts = Self.readPointerCounts()
    }

    func verifyPointer() throws {
        guard Self.readPointerCounts() == pointerCounts else {
            throw SendFailure("Pointer moved during automated input.")
        }
    }

    func key(_ code: Int, flags: CGEventFlags = []) throws {
        let events = try [true, false].map { down in
            guard let event = CGEvent(keyboardEventSource: source, virtualKey: CGKeyCode(code), keyDown: down) else {
                throw SendFailure("Could not create a keyboard event.")
            }
            event.flags = flags
            return event
        }
        events.forEach { $0.post(tap: .cghidEventTap) }
    }

    func command(_ code: Int) throws {
        try key(code, flags: .maskCommand)
    }

    func click(_ point: CGPoint) throws {
        let events = try [CGEventType.leftMouseDown, .leftMouseUp].map { kind in
            guard let event = CGEvent(mouseEventSource: source, mouseType: kind,
                                      mouseCursorPosition: point, mouseButton: .left) else {
                throw SendFailure("Could not create a mouse event.")
            }
            event.setIntegerValueField(.mouseEventClickState, value: 1)
            return event
        }
        events.forEach { $0.post(tap: .cghidEventTap) }
    }
}

func waitForCopy(_ board: NSPasteboard, after changeCount: Int, seconds: TimeInterval) -> Int? {
    let deadline = ProcessInfo.processInfo.systemUptime + seconds
    while ProcessInfo.processInfo.systemUptime < deadline {
        let current = board.changeCount
        if current != changeCount && board.string(forType: .string) != nil { return current }
        Thread.sleep(forTimeInterval: 0.008)
    }
    return nil
}

struct ClipboardSnapshot {
    // AppKit synthesizes these legacy aliases when redeclaring the two Qt types.
    static let qtPlaceholderAliases: Set<String> = [
        "dyn.ah62d4rv4gu80g55rf34he55qrv4gn25kf3u068prrf00npw1qzb0u2pyp7mgw25kkzwgw7c9k311e5pbsu",
        "dyn.ah62d4rv4gu80g55rf34he55qrv4gn25kf3u068prrf00npwvnftzn5xmqr10k3n9nmy0g4cfqvy1k14gr73g42py",
    ]
    struct Flavor {
        let type: NSPasteboard.PasteboardType
        let data: Data?
    }
    let singleItem: [Flavor]?
    let multipleItems: [[Flavor]]

    init(_ board: NSPasteboard) throws {
        let initialCount = board.changeCount
        let items = board.pasteboardItems ?? []
        if items.count <= 1 {
            // Qt/WeChat publishes a legacy type containing underscores. The
            // item APIs reject it, but the board-level legacy APIs preserve it.
            let qtPlaceholderTypes: Set<String> = [
                "com.trolltech.anymime.WeChat_RichEdit_Format",
                "com.trolltech.anymime.QQ_Unicode_RichEdit_Format",
            ]
            let hasPlainText = board.string(forType: .string) != nil
            singleItem = try (board.types ?? []).map { type in
                let data = board.data(forType: type)
                let knownPlaceholder = qtPlaceholderTypes.contains(type.rawValue)
                    || Self.qtPlaceholderAliases.contains(type.rawValue)
                guard data != nil || (hasPlainText && knownPlaceholder) else {
                    throw SendFailure("A clipboard flavor could not be preserved. Clipboard unchanged.")
                }
                return Flavor(type: type, data: data)
            }
            multipleItems = []
        } else {
            // A board-level lookup cannot identify separate items with the same
            // flavor. Never flatten them or skip an unreadable custom flavor.
            singleItem = nil
            multipleItems = try items.map { item in
                try item.types.map { type in
                    guard let data = item.data(forType: type) else {
                        throw SendFailure("A multi-item clipboard could not be preserved completely. Clipboard unchanged.")
                    }
                    return Flavor(type: type, data: data)
                }
            }
        }
        guard board.changeCount == initialCount else {
            throw SendFailure("The clipboard changed while preserving it.")
        }

        // Prove all captured types can be restored before any user input or
        // mutation of the real clipboard. This named board is not .general.
        let staging = NSPasteboard.withUniqueName()
        defer { staging.releaseGlobally() }
        try write(to: staging)
        guard board.changeCount == initialCount else {
            throw SendFailure("The clipboard changed while validating its snapshot.")
        }
    }

    func write(to board: NSPasteboard) throws {
        if let flavors = singleItem {
            board.declareTypes(flavors.map(\.type), owner: nil)
            for flavor in flavors {
                guard let data = flavor.data else { continue }
                guard board.setData(data, forType: flavor.type) else {
                    throw SendFailure("The complete clipboard snapshot could not be restored. No send click was dispatched.")
                }
            }
            let expectedTypes = flavors.map(\.type)
            let actualTypes = (board.types ?? []).filter {
                expectedTypes.contains($0) || !Self.qtPlaceholderAliases.contains($0.rawValue)
                    || board.data(forType: $0) != nil
            }
            guard actualTypes == expectedTypes, flavors.allSatisfy({
                board.data(forType: $0.type) == $0.data
            }) else {
                throw SendFailure("The restored clipboard did not match its complete snapshot. No send click was dispatched.")
            }
        } else {
            // Pasteboard items become bound to their first board. Rebuild fresh
            // items for every write so validation cannot consume the snapshot.
            let copies = try multipleItems.map { flavors in
                let item = NSPasteboardItem()
                for flavor in flavors {
                    guard let data = flavor.data, item.setData(data, forType: flavor.type) else {
                        throw SendFailure("A multi-item clipboard format cannot be restored. Clipboard unchanged.")
                    }
                }
                return item
            }
            board.clearContents()
            guard board.writeObjects(copies),
                  let written = board.pasteboardItems, written.count == multipleItems.count,
                  zip(written, multipleItems).allSatisfy({ left, right in
                      left.types == right.map(\.type) && right.allSatisfy {
                          left.data(forType: $0.type) == $0.data
                      }
                  }) else {
                throw SendFailure("The complete multi-item clipboard snapshot could not be restored. No send click was dispatched.")
            }
        }
    }
}

// Each nonblank logical line is one bubble. Preserve its characters exactly;
// accept LF, CRLF and CR input, but never turn separators into message content.
func messageLines(_ text: String) throws -> [String] {
    let normalized = text.replacingOccurrences(of: "\r\n", with: "\n")
        .replacingOccurrences(of: "\r", with: "\n")
    let lines = normalized.components(separatedBy: "\n").filter {
        !$0.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
    }
    guard !lines.isEmpty else { throw SendFailure("At least one nonblank line is required.") }
    return lines
}

// All effects are synchronous: a failure stops the sequence before later bubbles.
// Injected effects let the local mock verify the exact sequence without GUI input.
@discardableResult
func dispatchLines(_ text: String,
                   verify: () throws -> Void,
                   send: (String) throws -> Void,
                   delay: () -> TimeInterval = { Double.random(in: 3.0...4.0) },
                   sleep: (TimeInterval) -> Void = { Thread.sleep(forTimeInterval: $0) }) throws -> Int {
    let lines = try messageLines(text)
    for (index, line) in lines.enumerated() {
        if index > 0 {
            let seconds = delay()
            guard seconds.isFinite, (3.0...4.0).contains(seconds) else {
                throw SendFailure("The inter-line delay must be between 3 and 4 seconds.")
            }
            sleep(seconds)
        }
        try verify()
        try send(line)
    }
    return lines.count
}

// Read-only with respect to composer contents: the only input effect supplied
// by the caller is select-and-copy. No paste, deletion, or send action exists.
func readComposerDraft(board: NSPasteboard,
                       verify: () throws -> Void,
                       selectAndCopy: () throws -> Void) throws -> String {
    try verify()
    let original = board.changeCount
    let snapshot = try ClipboardSnapshot(board)
    var ownedCount: Int? = nil
    let restore = { () throws -> Void in
        guard let count = ownedCount, board.changeCount == count else { return }
        ownedCount = nil
        try snapshot.write(to: board)
    }
    defer {
        do { try restore() }
        catch { fputs("\(error.localizedDescription)\n", stderr) }
    }
    try selectAndCopy()
    let copied = waitForCopy(board, after: original, seconds: 0.35)
    if let copied, board.changeCount == copied { ownedCount = copied }
    try verify()
    if let copied {
        guard board.changeCount == copied, let draft = board.string(forType: .string) else {
            throw SendFailure("The clipboard changed while reading the composer.")
        }
        try restore()
        return draft
    }
    guard board.changeCount == original else {
        throw SendFailure("The composer copy did not return verifiable text.")
    }
    // An empty selection does not replace the board: never print stale data.
    return ""
}

func inspectComposer(_ target: Target) throws -> String {
    guard AXIsProcessTrusted(), CGPreflightPostEventAccess() else {
        throw SendFailure("macOS Accessibility and event-posting permissions are required.")
    }
    let input = Input()
    return try readComposerDraft(board: .general, verify: { try target.verify() }, selectAndCopy: {
        try input.click(target.composer)
        Thread.sleep(forTimeInterval: 0.04)
        input.capturePointer()
        try target.verify()
        try input.verifyPointer()
        try input.command(kVK_ANSI_A)
        try input.command(kVK_ANSI_C)
    })
}

// WeChat can localize its own Doge sticker token when pasting or copying.
func sameDraft(_ left: String, _ right: String) -> Bool {
    let canonical: (String) -> String = {
        $0.replacingOccurrences(of: "[Doge]", with: "[旺柴]")
    }
    return canonical(left) == canonical(right)
}

func dispatch(_ message: String, to target: Target) throws {
    guard !message.isEmpty, AXIsProcessTrusted(), CGPreflightPostEventAccess() else {
        throw SendFailure("Text and macOS Accessibility and event-posting permissions are required.")
    }
    try target.verify()

    let input = Input()
    let board = NSPasteboard.general
    let original = board.changeCount
    let snapshot = try ClipboardSnapshot(board)
    var ownedCount: Int? = nil
    let restore = { () throws -> Void in
        guard let count = ownedCount, board.changeCount == count else { return }
        ownedCount = nil
        try snapshot.write(to: board)
    }
    defer {
        do { try restore() }
        catch { fputs("\(error.localizedDescription)\n", stderr) }
    }

    try input.click(target.composer)
    Thread.sleep(forTimeInterval: 0.04)
    input.capturePointer()
    try target.verify()
    try input.verifyPointer()
    try input.command(kVK_ANSI_A)
    try input.command(kVK_ANSI_C)
    if let copied = waitForCopy(board, after: original, seconds: 0.12) {
        if board.changeCount == copied { ownedCount = copied }
        #if WECHAT_RETURN_SEND
        if board.changeCount == copied, board.string(forType: .string).map({ sameDraft($0, message) }) == true {
            try restore()
            try pressReturn(to: target, using: input)
            return
        }
        #endif
        throw SendFailure("The composer already holds text. No send click was dispatched.")
    }
    guard board.changeCount == original else {
        throw SendFailure("The clipboard changed while checking the composer.")
    }

    try input.key(kVK_RightArrow)
    board.clearContents()
    ownedCount = board.changeCount
    guard board.setString(message, forType: .string) else {
        throw SendFailure("Could not stage the exact Unicode text.")
    }
    let staged = board.changeCount
    ownedCount = staged
    try input.verifyPointer()
    try input.command(kVK_ANSI_V)
    Thread.sleep(forTimeInterval: 0.06)
    try target.verify()
    try input.verifyPointer()
    try input.command(kVK_ANSI_A)
    try input.command(kVK_ANSI_C)
    guard let copied = waitForCopy(board, after: staged, seconds: 0.35) else {
        throw SendFailure("The composer did not return a draft. No send click was dispatched.")
    }
    try target.verify()
    guard board.changeCount == copied else {
        throw SendFailure("The clipboard changed during read-back. No send click was dispatched.")
    }
    ownedCount = copied
    guard board.string(forType: .string).map({ sameDraft($0, message) }) == true else {
        throw SendFailure("The read-back does not match the exact draft. No send click was dispatched.")
    }
    try restore()
    try target.verify()
    #if WECHAT_RETURN_SEND
    try pressReturn(to: target, using: input)
    #else
    try input.click(target.button)
    #endif
}

func pressReturn(to target: Target, using input: Input) throws {
    try target.verify()
    try input.verifyPointer()
    try input.key(kVK_RightArrow)
    Thread.sleep(forTimeInterval: 0.10)
    try target.verify()
    try input.verifyPointer()
    try input.key(kVK_Return)
}

// Activate a visible title bar via an ordinary mouse click.
func focusByMouse(_ target: Target) throws {
    if (try? target.verify()) != nil { return }
    guard CGPreflightPostEventAccess() else {
        throw SendFailure("Event-posting permission is required.")
    }
    let point = CGPoint(x: target.bounds.midX, y: target.bounds.minY + 22)
    let rows = CGWindowListCopyWindowInfo(.optionOnScreenOnly, kCGNullWindowID)
        as? [[String: Any]] ?? []
    let top = rows.first { row in
        guard (row[kCGWindowLayer as String] as? Int ?? -1) >= 0,
              (row[kCGWindowAlpha as String] as? Double ?? 1) > 0,
              let raw = row[kCGWindowBounds as String] as? [String: Any],
              let bounds = CGRect(dictionaryRepresentation: raw as CFDictionary) else { return false }
        return bounds.contains(point)
    }
    let clickPoint: CGPoint
    if top?[kCGWindowNumber as String] as? CGWindowID == target.windowID,
       top?[kCGWindowOwnerPID as String] as? pid_t == target.pid {
        clickPoint = point
    } else {
        let system = AXUIElementCreateSystemWide()
        let candidates = [12.0, 20.0, 32.0, 44.0].map {
            CGPoint(x: target.bounds.maxX - $0, y: target.bounds.minY + 8)
        }
        guard let visibleEdge = candidates.first(where: { candidate in
            var hit: AXUIElement?
            guard AXUIElementCopyElementAtPosition(
                system, Float(candidate.x), Float(candidate.y), &hit
            ) == .success, let hit else { return false }
            var pid: pid_t = 0
            var role: CFTypeRef?
            var title: CFTypeRef?
            return AXUIElementGetPid(hit, &pid) == .success && pid == target.pid
                && AXUIElementCopyAttributeValue(hit, kAXRoleAttribute as CFString, &role) == .success
                && role as? String == kAXWindowRole
                && AXUIElementCopyAttributeValue(hit, kAXTitleAttribute as CFString, &title) == .success
                && title as? String == target.title
        }) else { throw SendFailure("Target title bar is covered.") }
        clickPoint = visibleEdge
    }
    try Input().click(clickPoint)
    let deadline = ProcessInfo.processInfo.systemUptime + 0.75
    repeat {
        if (try? target.verify()) != nil { return }
        Thread.sleep(forTimeInterval: 0.05)
    } while ProcessInfo.processInfo.systemUptime < deadline
    try target.verify()
}

// MARK: - CLI
do {
    let args = CommandLine.arguments
    guard args.count == 13 || args.count == 14,
          let pid = pid_t(args[2]), let window = CGWindowID(args[3]) else {
        throw SendFailure("Usage: sender --check|--read-draft|--inspect-composer|--send|--send-lines PID WINDOW TITLE X Y WIDTH HEIGHT COMPOSER_X COMPOSER_Y BUTTON_X BUTTON_Y [TEXT]")
    }
    let numbers = args[5...12].compactMap(Double.init)
    guard numbers.count == 8, numbers.allSatisfy(\.isFinite) else {
        throw SendFailure("The calibrated coordinates must be finite numbers.")
    }
    let target = Target(pid: pid, windowID: window, title: args[4],
                        bounds: CGRect(x: numbers[0], y: numbers[1], width: numbers[2], height: numbers[3]),
                        composer: CGPoint(x: numbers[4], y: numbers[5]),
                        button: CGPoint(x: numbers[6], y: numbers[7]))
    let started = ProcessInfo.processInfo.systemUptime
    if args[1] == "--mouse-focus", args.count == 13 {
        try focusByMouse(target)
        print("mouse_focus_verified")
    } else if args[1] == "--check", args.count == 13 {
        try target.verify(active: false)
        print("target_verified_without_input")
    } else if ["--read-draft", "--inspect-composer"].contains(args[1]), args.count == 13 {
        let draft = try inspectComposer(target)
        FileHandle.standardOutput.write(Data(draft.utf8))
    } else if ["--send", "--resume-draft"].contains(args[1]), args.count == 14 {
        if args[1] == "--resume-draft" {
            let existing = try inspectComposer(target)
            if existing.isEmpty {
                // The caller reconciled this attempt against a stable message snapshot.
                // dispatch checks the composer again before inserting anything.
                try dispatch(args[13], to: target)
            } else if sameDraft(existing, args[13]) {
                try pressReturn(to: target, using: Input())
            } else {
                throw SendFailure("The original draft is no longer in the composer.")
            }
        } else {
            try dispatch(args[13], to: target)
        }
        let elapsed = Int((ProcessInfo.processInfo.systemUptime - started) * 1000)
        print("send_click_dispatched_ms=\(elapsed)")
    } else if args[1] == "--send-lines", args.count == 14 {
        let count = try dispatchLines(args[13], verify: { try target.verify() },
                                      send: { try dispatch($0, to: target) })
        let elapsed = Int((ProcessInfo.processInfo.systemUptime - started) * 1000)
        print("send_clicks_dispatched=\(count) elapsed_ms=\(elapsed)")
    } else {
        throw SendFailure("Use --check or --read-draft without text, --send with one exact message, or --send-lines with one message per nonblank line.")
    }
} catch {
    fputs("\(error.localizedDescription)\n", stderr)
    exit(1)
}
