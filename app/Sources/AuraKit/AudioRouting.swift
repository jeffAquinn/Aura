import AVFoundation
import CoreAudio
import Foundation
import Observation

public enum AuraAudioDirection: String, CaseIterable, Codable, Sendable {
    case input
    case output
}

public enum AuraMicrophonePermission: String, Codable, Sendable, Equatable {
    case unknown
    case denied
    case granted

    public var label: String {
        switch self {
        case .unknown: return "Not requested"
        case .denied: return "No access"
        case .granted: return "Allowed"
        }
    }

    public var symbol: String {
        switch self {
        case .unknown: return "questionmark.circle"
        case .denied: return "mic.slash"
        case .granted: return "checkmark.circle"
        }
    }
}

/// A hardware device visible to Core Audio. `uid` is the persisted identity; `objectID` is
/// intentionally treated as a runtime handle because Core Audio may assign a different object ID
/// after a device is unplugged and reconnected.
public struct AuraAudioDevice: Identifiable, Equatable, Sendable {
    public let uid: String
    public let name: String
    public let objectID: UInt32
    public let hasInput: Bool
    public let hasOutput: Bool
    public let isDefaultInput: Bool
    public let isDefaultOutput: Bool

    public var id: String { uid }

    public init(uid: String, name: String, objectID: UInt32, hasInput: Bool, hasOutput: Bool,
                isDefaultInput: Bool = false, isDefaultOutput: Bool = false) {
        self.uid = uid
        self.name = name
        self.objectID = objectID
        self.hasInput = hasInput
        self.hasOutput = hasOutput
        self.isDefaultInput = isDefaultInput
        self.isDefaultOutput = isDefaultOutput
    }
}

/// Aura-owned audio inventory and preference state. This object never changes the macOS-wide
/// default route. It only supplies the selected Aura input to Whisper and remembers the user's
/// output preference for the Aura playback route.
@MainActor
@Observable
public final class AuraAudioRouting {
    public private(set) var devices: [AuraAudioDevice] = []
    public private(set) var microphonePermission: AuraMicrophonePermission = .unknown
    public private(set) var preferredInputUID: String?
    public private(set) var preferredOutputUID: String?

    @ObservationIgnored private let defaults: UserDefaults
    @ObservationIgnored private let inventory: @Sendable () -> [AuraAudioDevice]
    @ObservationIgnored private let permissionProvider: @Sendable () -> AuraMicrophonePermission
    @ObservationIgnored private var preferredInputName: String?
    @ObservationIgnored private var preferredOutputName: String?
    @ObservationIgnored private var monitoring = false
    @ObservationIgnored private var listenerBlocks: [(AudioObjectPropertyAddress, AudioObjectPropertyListenerBlock)] = []

    /// Called on the main actor when the effective Aura input changes, including a fallback after
    /// a selected device disappears. The value is a runtime Core Audio object ID, not a persisted
    /// identity.
    public var onInputDeviceChanged: (@MainActor (UInt32?) -> Void)?

    public init(defaults: UserDefaults = .standard) {
        self.defaults = defaults
        self.inventory = AuraAudioDeviceInventory.devices
        self.permissionProvider = AuraAudioDeviceInventory.permission
        preferredInputUID = defaults.string(forKey: Self.preferredInputKey)
        preferredOutputUID = defaults.string(forKey: Self.preferredOutputKey)
        preferredInputName = defaults.string(forKey: Self.preferredInputNameKey)
        preferredOutputName = defaults.string(forKey: Self.preferredOutputNameKey)
        microphonePermission = AuraAudioDeviceInventory.permission()
    }

    init(defaults: UserDefaults,
         inventory: @escaping @Sendable () -> [AuraAudioDevice],
         permissionProvider: @escaping @Sendable () -> AuraMicrophonePermission) {
        self.defaults = defaults
        self.inventory = inventory
        self.permissionProvider = permissionProvider
        preferredInputUID = defaults.string(forKey: Self.preferredInputKey)
        preferredOutputUID = defaults.string(forKey: Self.preferredOutputKey)
        preferredInputName = defaults.string(forKey: Self.preferredInputNameKey)
        preferredOutputName = defaults.string(forKey: Self.preferredOutputNameKey)
        microphonePermission = permissionProvider()
    }

    public var inputDevices: [AuraAudioDevice] {
        devices.filter(\.hasInput)
    }

    public var outputDevices: [AuraAudioDevice] {
        devices.filter(\.hasOutput)
    }

    /// The selected input when present, otherwise the current system default input, otherwise the
    /// first available input. The fallback is local to Aura's capture engine.
    public var activeInputDevice: AuraAudioDevice? {
        if let preferredInputUID,
           let preferred = inputDevices.first(where: { $0.uid == preferredInputUID }) {
            return preferred
        }
        if let preferredInputName,
           let preferred = inputDevices.first(where: { $0.name == preferredInputName }) {
            return preferred
        }
        return inputDevices.first(where: \.isDefaultInput) ?? inputDevices.first
    }

    public var activeOutputDevice: AuraAudioDevice? {
        if let preferredOutputUID,
           let preferred = outputDevices.first(where: { $0.uid == preferredOutputUID }) {
            return preferred
        }
        if let preferredOutputName,
           let preferred = outputDevices.first(where: { $0.name == preferredOutputName }) {
            return preferred
        }
        return outputDevices.first(where: \.isDefaultOutput) ?? outputDevices.first
    }

    public var inputStatus: String {
        guard microphonePermission != .denied else { return "Microphone permission is denied." }
        guard !inputDevices.isEmpty else { return "No microphone devices are connected." }
        guard let active = activeInputDevice else { return "No microphone route is available." }
        if let preferredInputUID, !inputDevices.contains(where: { $0.uid == preferredInputUID }) {
            return "Selected microphone unavailable; using \(active.name)."
        }
        return "Aura is using \(active.name)."
    }

    public func startMonitoring() {
        guard !monitoring else {
            refresh()
            return
        }
        monitoring = true
        installListeners()
        refresh()
    }

    public func stopMonitoring() {
        guard monitoring else { return }
        removeListeners()
        monitoring = false
    }

    public func refresh() {
        let oldActive = activeInputDevice?.uid
        microphonePermission = permissionProvider()
        devices = inventory().sorted {
            $0.name.localizedCaseInsensitiveCompare($1.name) == .orderedAscending
        }
        let newActive = activeInputDevice
        if oldActive != newActive?.uid {
            onInputDeviceChanged?(newActive?.objectID)
        }
    }

    public func selectInput(uid: String?) {
        let oldActive = activeInputDevice?.uid
        let selected = uid.flatMap { requestedUID in
            inputDevices.first(where: { $0.uid == requestedUID })
        }
        preferredInputUID = selected?.uid
        preferredInputName = selected?.name
        persist(preferredInputUID, key: Self.preferredInputKey)
        persist(preferredInputName, key: Self.preferredInputNameKey)
        notifyIfInputChanged(from: oldActive)
    }

    public func selectOutput(uid: String?) {
        let selected = uid.flatMap { requestedUID in
            outputDevices.first(where: { $0.uid == requestedUID })
        }
        preferredOutputUID = selected?.uid
        preferredOutputName = selected?.name
        persist(preferredOutputUID, key: Self.preferredOutputKey)
        persist(preferredOutputName, key: Self.preferredOutputNameKey)
    }

    public func requestMicrophonePermission() async -> AuraMicrophonePermission {
        let granted: Bool
        if AVAudioApplication.shared.recordPermission == .granted {
            granted = true
        } else {
            granted = await withCheckedContinuation { continuation in
                AVAudioApplication.requestRecordPermission { granted in
                    continuation.resume(returning: granted)
                }
            }
        }
        microphonePermission = granted ? .granted : .denied
        return microphonePermission
    }

    private func notifyIfInputChanged(from oldActive: String?) {
        let newActive = activeInputDevice
        if oldActive != newActive?.uid {
            onInputDeviceChanged?(newActive?.objectID)
        }
    }

    private func persist(_ value: String?, key: String) {
        if let value {
            defaults.set(value, forKey: key)
        } else {
            defaults.removeObject(forKey: key)
        }
    }

    private func installListeners() {
        let addresses = [
            AudioObjectPropertyAddress(
                mSelector: kAudioHardwarePropertyDevices,
                mScope: kAudioObjectPropertyScopeGlobal,
                mElement: kAudioObjectPropertyElementMain
            ),
            AudioObjectPropertyAddress(
                mSelector: kAudioHardwarePropertyDefaultInputDevice,
                mScope: kAudioObjectPropertyScopeGlobal,
                mElement: kAudioObjectPropertyElementMain
            ),
            AudioObjectPropertyAddress(
                mSelector: kAudioHardwarePropertyDefaultOutputDevice,
                mScope: kAudioObjectPropertyScopeGlobal,
                mElement: kAudioObjectPropertyElementMain
            ),
        ]

        for address in addresses {
            let block: AudioObjectPropertyListenerBlock = { [weak self] _, _ in
                Task { @MainActor [weak self] in self?.refresh() }
            }
            var mutableAddress = address
            let status = AudioObjectAddPropertyListenerBlock(
                AudioObjectID(kAudioObjectSystemObject),
                &mutableAddress,
                DispatchQueue.main,
                block
            )
            if status == noErr {
                listenerBlocks.append((address, block))
            }
        }
    }

    private func removeListeners() {
        for (address, block) in listenerBlocks {
            var mutableAddress = address
            _ = AudioObjectRemovePropertyListenerBlock(
                AudioObjectID(kAudioObjectSystemObject),
                &mutableAddress,
                DispatchQueue.main,
                block
            )
        }
        listenerBlocks.removeAll()
    }

    private static let preferredInputKey = "Aura.AudioRouting.preferredInputUID"
    private static let preferredOutputKey = "Aura.AudioRouting.preferredOutputUID"
    private static let preferredInputNameKey = "Aura.AudioRouting.preferredInputName"
    private static let preferredOutputNameKey = "Aura.AudioRouting.preferredOutputName"
}

private enum AuraAudioDeviceInventory {
    static func devices() -> [AuraAudioDevice] {
        let ids = deviceIDs()
        let defaultInput = defaultDeviceID(selector: kAudioHardwarePropertyDefaultInputDevice)
        let defaultOutput = defaultDeviceID(selector: kAudioHardwarePropertyDefaultOutputDevice)
        return ids.compactMap { id in
            let input = hasChannels(id, scope: kAudioObjectPropertyScopeInput)
            let output = hasChannels(id, scope: kAudioObjectPropertyScopeOutput)
            guard input || output else { return nil }
            return AuraAudioDevice(
                uid: stringProperty(id, selector: kAudioDevicePropertyDeviceUID) ?? "object-(id)",
                name: stringProperty(id, selector: kAudioObjectPropertyName) ?? "Audio device (id)",
                objectID: id,
                hasInput: input,
                hasOutput: output,
                isDefaultInput: id == defaultInput,
                isDefaultOutput: id == defaultOutput
            )
        }
    }

    static func permission() -> AuraMicrophonePermission {
        switch AVAudioApplication.shared.recordPermission {
        case .granted: return .granted
        case .denied: return .denied
        case .undetermined: return .unknown
        @unknown default: return .unknown
        }
    }

    private static func deviceIDs() -> [AudioDeviceID] {
        var address = AudioObjectPropertyAddress(
            mSelector: kAudioHardwarePropertyDevices,
            mScope: kAudioObjectPropertyScopeGlobal,
            mElement: kAudioObjectPropertyElementMain
        )
        var size: UInt32 = 0
        guard AudioObjectGetPropertyDataSize(
            AudioObjectID(kAudioObjectSystemObject), &address, 0, nil, &size
        ) == noErr else { return [] }
        let count = Int(size) / MemoryLayout<AudioDeviceID>.size
        guard count > 0 else { return [] }
        var ids = [AudioDeviceID](repeating: AudioDeviceID(kAudioObjectUnknown), count: count)
        guard AudioObjectGetPropertyData(
            AudioObjectID(kAudioObjectSystemObject), &address, 0, nil, &size, &ids
        ) == noErr else { return [] }
        return ids
    }

    private static func defaultDeviceID(selector: AudioObjectPropertySelector) -> AudioDeviceID? {
        var address = AudioObjectPropertyAddress(
            mSelector: selector,
            mScope: kAudioObjectPropertyScopeGlobal,
            mElement: kAudioObjectPropertyElementMain
        )
        var id = AudioDeviceID(kAudioObjectUnknown)
        var size = UInt32(MemoryLayout<AudioDeviceID>.size)
        guard AudioObjectGetPropertyData(
            AudioObjectID(kAudioObjectSystemObject), &address, 0, nil, &size, &id
        ) == noErr, id != AudioDeviceID(kAudioObjectUnknown) else { return nil }
        return id
    }

    private static func stringProperty(_ deviceID: AudioDeviceID,
                                       selector: AudioObjectPropertySelector) -> String? {
        var address = AudioObjectPropertyAddress(
            mSelector: selector,
            mScope: kAudioObjectPropertyScopeGlobal,
            mElement: kAudioObjectPropertyElementMain
        )
        var value: Unmanaged<CFString>?
        var size = UInt32(MemoryLayout<Unmanaged<CFString>?>.size)
        guard AudioObjectGetPropertyData(deviceID, &address, 0, nil, &size, &value) == noErr,
              let value else { return nil }
        return value.takeUnretainedValue() as String
    }

    private static func hasChannels(_ deviceID: AudioDeviceID,
                                    scope: AudioObjectPropertyScope) -> Bool {
        var address = AudioObjectPropertyAddress(
            mSelector: kAudioDevicePropertyStreamConfiguration,
            mScope: scope,
            mElement: kAudioObjectPropertyElementMain
        )
        var size: UInt32 = 0
        guard AudioObjectGetPropertyDataSize(deviceID, &address, 0, nil, &size) == noErr,
              size >= UInt32(MemoryLayout<AudioBufferList>.size) else { return false }
        let rawList = UnsafeMutableRawPointer.allocate(
            byteCount: Int(size), alignment: MemoryLayout<AudioBufferList>.alignment
        )
        defer { rawList.deallocate() }
        let list = rawList.assumingMemoryBound(to: AudioBufferList.self)
        guard AudioObjectGetPropertyData(deviceID, &address, 0, nil, &size, list) == noErr else {
            return false
        }
        return UnsafeMutableAudioBufferListPointer(list).contains { $0.mNumberChannels > 0 }
    }
}
