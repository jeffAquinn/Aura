import Foundation
import Testing
@testable import AuraKit

private final class AudioInventoryBox: @unchecked Sendable {
    var devices: [AuraAudioDevice]

    init(_ devices: [AuraAudioDevice]) {
        self.devices = devices
    }
}

@MainActor
struct AudioRoutingTests {
    @Test func selectionPersistsAndUsesAStableUID() {
        let suiteName = "Aura.AudioRoutingTests.\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suiteName)!
        defer { defaults.removePersistentDomain(forName: suiteName) }

        let devices = [
            AuraAudioDevice(uid: "builtin-mic", name: "Mac microphone", objectID: 1,
                            hasInput: true, hasOutput: false, isDefaultInput: true),
            AuraAudioDevice(uid: "headset", name: "Headset", objectID: 2,
                            hasInput: true, hasOutput: true, isDefaultOutput: true),
        ]
        let routing = AuraAudioRouting(defaults: defaults, inventory: { devices }, permissionProvider: { .granted })
        routing.refresh()
        routing.selectInput(uid: "headset")
        routing.selectOutput(uid: "headset")

        let reloaded = AuraAudioRouting(defaults: defaults, inventory: { devices }, permissionProvider: { .granted })
        reloaded.refresh()

        #expect(reloaded.preferredInputUID == "headset")
        #expect(reloaded.preferredOutputUID == "headset")
        #expect(reloaded.activeInputDevice?.name == "Headset")
        #expect(reloaded.activeOutputDevice?.name == "Headset")
    }

    @Test func aDisconnectedSelectionFallsBackWithoutChangingThePreference() {
        let suiteName = "Aura.AudioRoutingTests.\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suiteName)!
        defer { defaults.removePersistentDomain(forName: suiteName) }

        let builtIn = AuraAudioDevice(uid: "builtin-mic", name: "Mac microphone", objectID: 1,
                                      hasInput: true, hasOutput: false, isDefaultInput: true)
        let headset = AuraAudioDevice(uid: "headset", name: "Headset", objectID: 2,
                                      hasInput: true, hasOutput: true)
        let box = AudioInventoryBox([builtIn, headset])
        let routing = AuraAudioRouting(defaults: defaults, inventory: { box.devices }, permissionProvider: { .granted })
        routing.refresh()
        routing.selectInput(uid: "headset")

        box.devices = [builtIn]
        routing.refresh()

        #expect(routing.preferredInputUID == "headset")
        #expect(routing.activeInputDevice?.uid == "builtin-mic")
        #expect(routing.inputStatus.contains("Selected microphone unavailable"))
    }

    @Test func permissionIsSeparateFromDeviceAvailability() {
        let suiteName = "Aura.AudioRoutingTests.\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suiteName)!
        defer { defaults.removePersistentDomain(forName: suiteName) }

        let mic = AuraAudioDevice(uid: "mic", name: "Microphone", objectID: 1,
                                  hasInput: true, hasOutput: false, isDefaultInput: true)
        let routing = AuraAudioRouting(defaults: defaults, inventory: { [mic] }, permissionProvider: { .denied })
        routing.refresh()

        #expect(routing.microphonePermission == .denied)
        #expect(routing.inputDevices.count == 1)
        #expect(routing.inputStatus == "Microphone permission is denied.")
    }

    @Test func inputSelectionNotifiesWhisperOfTheEffectiveRuntimeDevice() {
        let suiteName = "Aura.AudioRoutingTests.\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suiteName)!
        defer { defaults.removePersistentDomain(forName: suiteName) }

        let devices = [
            AuraAudioDevice(uid: "builtin-mic", name: "Mac microphone", objectID: 1,
                            hasInput: true, hasOutput: false, isDefaultInput: true),
            AuraAudioDevice(uid: "headset", name: "Headset", objectID: 2,
                            hasInput: true, hasOutput: false),
        ]
        let routing = AuraAudioRouting(defaults: defaults, inventory: { devices }, permissionProvider: { .granted })
        var notified: UInt32?
        routing.onInputDeviceChanged = { notified = $0 }
        routing.refresh()
        routing.selectInput(uid: "headset")

        #expect(notified == 2)
    }
}
