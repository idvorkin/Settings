#!/usr/bin/env swift
// mic: use an external microphone as the Mac's default input whenever one is connected.
//
//   mic            switch to an external mic if there is one, and say what is in use
//   mic list       every input, and which one is in use
//   mic watch      switch now, and again each time an external mic is connected
//   mic install    run `watch` at login; `mic uninstall` removes it
//
// External means USB, Thunderbolt, FireWire, PCI or DisplayPort/HDMI. Left out on purpose: Bluetooth (using a
// headset's mic drops its sound to call quality), a phone's Continuity mic, and virtual devices such as Camo.
// `watch` acts only when a mic is connected, so picking another input by hand afterwards sticks.
import CoreAudio
import Foundation

struct Input {
    let id: AudioDeviceID
    let name: String
    let uid: String
    let transport: UInt32
    var external: Bool {
        [
            kAudioDeviceTransportTypeUSB, kAudioDeviceTransportTypeThunderbolt, kAudioDeviceTransportTypeFireWire,
            kAudioDeviceTransportTypePCI, kAudioDeviceTransportTypeDisplayPort, kAudioDeviceTransportTypeHDMI,
        ].contains(transport)
    }
}

let system = AudioObjectID(kAudioObjectSystemObject)

func address(_ selector: AudioObjectPropertySelector, _ scope: AudioObjectPropertyScope = kAudioObjectPropertyScopeGlobal)
    -> AudioObjectPropertyAddress
{
    AudioObjectPropertyAddress(mSelector: selector, mScope: scope, mElement: kAudioObjectPropertyElementMain)
}

func ids(_ object: AudioObjectID, _ where_: AudioObjectPropertyAddress) -> [AudioObjectID] {
    var a = where_, size: UInt32 = 0
    guard AudioObjectGetPropertyDataSize(object, &a, 0, nil, &size) == noErr, size > 0 else { return [] }
    var out = [AudioObjectID](repeating: 0, count: Int(size) / MemoryLayout<AudioObjectID>.size)
    guard AudioObjectGetPropertyData(object, &a, 0, nil, &size, &out) == noErr else { return [] }
    return out
}

func text(_ id: AudioDeviceID, _ selector: AudioObjectPropertySelector) -> String {
    var a = address(selector), size = UInt32(MemoryLayout<CFString?>.size)
    var value: Unmanaged<CFString>?
    guard AudioObjectGetPropertyData(id, &a, 0, nil, &size, &value) == noErr, let value else { return "?" }
    return value.takeRetainedValue() as String
}

func inputs() -> [Input] {
    ids(system, address(kAudioHardwarePropertyDevices)).compactMap { id in
        guard !ids(id, address(kAudioDevicePropertyStreams, kAudioObjectPropertyScopeInput)).isEmpty else { return nil }
        var a = address(kAudioDevicePropertyTransportType), transport: UInt32 = 0, size: UInt32 = 4
        AudioObjectGetPropertyData(id, &a, 0, nil, &size, &transport)
        return Input(
            id: id, name: text(id, kAudioObjectPropertyName), uid: text(id, kAudioDevicePropertyDeviceUID),
            transport: transport)
    }
}

func current() -> AudioDeviceID { ids(system, address(kAudioHardwarePropertyDefaultInputDevice)).first ?? 0 }

func use(_ mic: Input) -> Bool {
    var a = address(kAudioHardwarePropertyDefaultInputDevice), id = mic.id
    let status = AudioObjectSetPropertyData(system, &a, 0, nil, UInt32(MemoryLayout<AudioDeviceID>.size), &id)
    return status == noErr
}

func say(_ line: String) {
    print(line)
    fflush(stdout)
}

/// Switch to one of `mics` unless an external mic is already in use. Returns false only when a switch failed.
@discardableResult
func prefer(_ mics: [Input]) -> Bool {
    let now = current(), all = inputs()
    let name = all.first { $0.id == now }?.name ?? "no input"
    if all.contains(where: { $0.id == now && $0.external }) {
        say("already on \(name)")
        return true
    }
    guard let mic = mics.first(where: \.external) else {
        say("no external mic; staying on \(name)")
        return true
    }
    guard use(mic) else {
        say("could not switch to \(mic.name); still on \(name)")
        return false
    }
    say("switched from \(name) to \(mic.name)")
    return true
}

func watch() -> Never {
    setvbuf(stdout, nil, _IOLBF, 0)
    prefer(inputs())
    var known = Set(inputs().map(\.uid))
    var a = address(kAudioHardwarePropertyDevices)
    let status = AudioObjectAddPropertyListenerBlock(system, &a, .main) { _, _ in
        // A USB mic can appear before its input does, and macOS may pick a default of its own: let it settle.
        DispatchQueue.main.asyncAfter(deadline: .now() + 1.5) {
            let all = inputs()
            let new = all.filter { !known.contains($0.uid) }
            known = Set(all.map(\.uid))
            if new.contains(where: \.external) { prefer(new) }
        }
    }
    guard status == noErr else {
        say("cannot watch audio devices (\(status))")
        exit(1)
    }
    dispatchMain()
}

// MARK: the login agent

let label = "com.idvorkin.mic"
let home = FileManager.default.homeDirectoryForCurrentUser
let plist = home.appending(path: "Library/LaunchAgents/\(label).plist")
let installed = home.appending(path: ".local/bin/mic")
let log = home.appending(path: "Library/Logs/mic.log")

@discardableResult
func launchctl(_ args: String...) -> Int32 {
    let p = Process()
    p.executableURL = URL(filePath: "/bin/launchctl")
    p.arguments = args
    p.standardError = FileHandle.nullDevice
    do { try p.run() } catch { return -1 }
    p.waitUntilExit()
    return p.terminationStatus
}

func uninstall() {
    launchctl("bootout", "gui/\(getuid())/\(label)")
    try? FileManager.default.removeItem(at: plist)
}

func install() throws {
    guard FileManager.default.isExecutableFile(atPath: installed.path) else {
        say("build it first: swiftc -O mac/mic.swift -o \(installed.path)")
        exit(1)
    }
    uninstall()
    let job: [String: Any] = [
        "Label": label, "ProgramArguments": [installed.path, "watch"], "RunAtLoad": true, "KeepAlive": true,
        "StandardOutPath": log.path, "StandardErrorPath": log.path,
    ]
    try PropertyListSerialization.data(fromPropertyList: job, format: .xml, options: 0).write(to: plist)
    for _ in 0..<10 {  // bootout finishes a moment after it returns
        if launchctl("bootstrap", "gui/\(getuid())", plist.path) == 0 {
            say("installed: \(label), log at \(log.path)")
            return
        }
        usleep(300_000)
    }
    say("launchctl would not start \(label)")
    exit(1)
}

switch CommandLine.arguments.dropFirst().first {
case nil: exit(prefer(inputs()) ? 0 : 1)
case "list":
    let now = current()
    for i in inputs() { say("\(i.id == now ? "*" : " ") \(i.name)\(i.external ? "  (external)" : "")") }
case "watch": watch()
case "install": try install()
case "uninstall":
    uninstall()
    say("removed \(label)")
default:
    say("usage: mic [list | watch | install | uninstall]")
    exit(2)
}
