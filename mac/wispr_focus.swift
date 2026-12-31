// What mac/wispr_hands_free.py needs to know about the front app, in a few ms
// rather than System Events' ~250 ms:
//
//   <bundle id>|<focused element role>|<focused window subrole>
//
// Prints nothing and exits 2 without Accessibility access (1 for any other
// failure), so the caller falls back to System Events and tells Igor to grant it;
// why goes to stderr, which the caller logs. Built on demand into ~/.cache by the caller.

import AppKit
import ApplicationServices

func attribute(_ element: AXUIElement, _ name: String) -> CFTypeRef? {
    var value: CFTypeRef?
    return AXUIElementCopyAttributeValue(element, name as CFString, &value) == .success ? value : nil
}

func string(_ element: CFTypeRef?, _ name: String) -> String {
    guard let element, CFGetTypeID(element) == AXUIElementGetTypeID() else { return "none" }
    return attribute(element as! AXUIElement, name) as? String ?? "none"
}

func fail(_ why: String, code: Int32 = 1) -> Never {
    FileHandle.standardError.write("wispr_focus: \(why)\n".data(using: .utf8)!)
    exit(code)
}

guard AXIsProcessTrusted() else {
    fail("no Accessibility access for this process (or the app that launched it)", code: 2)
}
guard let front = NSWorkspace.shared.frontmostApplication else { fail("no frontmost app") }
let app = AXUIElementCreateApplication(front.processIdentifier)
let role = string(attribute(app, kAXFocusedUIElementAttribute), kAXRoleAttribute)
let subrole = string(attribute(app, kAXFocusedWindowAttribute), kAXSubroleAttribute)
print("\(front.bundleIdentifier ?? "none")|\(role)|\(subrole)")
