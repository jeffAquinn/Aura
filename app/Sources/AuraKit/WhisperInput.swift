import AVFoundation
import AudioToolbox
import Foundation
import Observation

public enum WhisperInputCommand: Equatable, Sendable {
    case send
    case delete

    /// Commands are deliberately exact and are considered only after recording has stopped.
    public static func parse(_ text: String) -> Self? {
        let normalized = text
            .trimmingCharacters(in: .whitespacesAndNewlines)
            .trimmingCharacters(in: .punctuationCharacters)
            .lowercased()
        switch normalized {
        case "send": return .send
        case "delete": return .delete
        default: return nil
        }
    }
}

/// Keeps live transcription from overwriting a user's edit made during recording.
/// Once the current field no longer matches the last speech-rendered value, the
/// user's edit owns the field until the next recording session starts.
public struct WhisperDraftGate: Equatable, Sendable {
    private var lastGeneratedText: String

    public init(initialText: String = "") {
        self.lastGeneratedText = initialText
    }

    public mutating func reset(to text: String) {
        lastGeneratedText = text
    }

    public mutating func accept(currentText: String, nextGeneratedText: String) -> String? {
        guard currentText == lastGeneratedText else { return nil }
        lastGeneratedText = nextGeneratedText
        return nextGeneratedText
    }
}

public enum WhisperInputState: Equatable, Sendable {
    case idle
    case starting
    case recording
    case stopping
    case failed(String)

    public var isActive: Bool {
        switch self {
        case .starting, .recording, .stopping: return true
        case .idle, .failed: return false
        }
    }

    public var isPreparing: Bool {
        if case .starting = self { return true }
        return false
    }
}

public enum WhisperInputError: Error, LocalizedError, Equatable, Sendable {
    case permissionDenied
    case noInputDevice
    case noAudioSignal
    case noSpeech
    case timedOut
    case inputChanged
    case unsupportedInputFormat
    case converterUnavailable
    case captureFailed(String)

    public var errorDescription: String? {
        switch self {
        case .permissionDenied:
            return "Microphone access is not enabled for Aura."
        case .noInputDevice:
            return "Aura could not find an audio input device."
        case .noAudioSignal:
            return "Aura did not receive microphone audio. Check the selected input device and try again."
        case .noSpeech:
            return "No speech recognized. Try again closer to the microphone."
        case .timedOut:
            return "Dictation timed out. Try a shorter message."
        case .inputChanged:
            return "The microphone changed or disconnected. Check your input and try again."
        case .unsupportedInputFormat:
            return "Aura could not read the microphone's audio format."
        case .converterUnavailable:
            return "Aura could not prepare the microphone for 16 kHz transcription."
        case let .captureFailed(detail):
            return detail.isEmpty ? "Aura could not start microphone capture." : "Aura could not start microphone capture: \(detail)"
        }
    }
}

/// The capture facts collected for one audio tap callback. This is deliberately separate from
/// the transcription stream so a silent or failed converter cannot disappear without evidence.
struct WhisperInputFrame: Sendable {
    let deviceID: UInt32
    let rawFrameLength: Int
    let sampleRate: Double
    let channelCount: Int
    let rawPeak: Float
    let samples: [Float]
    let conversionFailed: Bool
}

typealias WhisperInputFrameHandler = @Sendable (WhisperInputFrame) -> Void

public struct WhisperInputDiagnostics: Equatable, Sendable {
    public let selectedDeviceID: UInt32?
    public private(set) var tapCallbackCount = 0
    public private(set) var rawSampleCount = 0
    public private(set) var convertedSampleCount = 0
    public private(set) var peakLevel: Float = 0
    public private(set) var sampleRate: Double = 0
    public private(set) var channelCount = 0
    public private(set) var conversionFailureCount = 0

    public init(selectedDeviceID: UInt32? = nil) {
        self.selectedDeviceID = selectedDeviceID
    }

    var summary: String {
        let device = selectedDeviceID.map(String.init) ?? "automatic"
        let format = sampleRate > 0 ? String(Int(sampleRate)) + " Hz / " + String(channelCount) + " ch" : "unknown format"
        return "Capture diagnostics: " + String(tapCallbackCount) + " tap callbacks, " + String(rawSampleCount) + " raw samples, " + String(convertedSampleCount) + " converted samples, peak " + String(peakLevel) + ", " + format + ", device " + device + ", " + String(conversionFailureCount) + " conversion failures."
    }

    mutating func record(_ frame: WhisperInputFrame) {
        tapCallbackCount += 1
        rawSampleCount += frame.rawFrameLength
        convertedSampleCount += frame.samples.count
        peakLevel = max(peakLevel, frame.rawPeak)
        sampleRate = frame.sampleRate
        channelCount = frame.channelCount
        if frame.conversionFailed { conversionFailureCount += 1 }
    }
}

protocol WhisperInputCapturing: AnyObject {
    func start(inputDeviceID: UInt32?, onFrame: @escaping WhisperInputFrameHandler) throws
    func setInputDevice(_ deviceID: UInt32?) throws
    func stop()
}

extension WhisperInputCapturing {
    func setInputDevice(_ deviceID: UInt32?) throws {}
}

/// Shared press-to-talk coordinator for ChatView and HOLTerminalView. It owns one streaming
/// Whisper engine for the app, while each view supplies its own draft-update and command actions.
@MainActor
@Observable
public final class WhisperInputController {
    public private(set) var state: WhisperInputState = .idle
    public private(set) var transcript = ""
    /// How many of its first words two live passes agree on. The rest are Whisper's newest guesses.
    public private(set) var sureWords = 0
    public private(set) var diagnostics = WhisperInputDiagnostics()
    /// The latest mic peaks of a dictation, oldest first, for the composer's waveform (as ChatGPT shows it).
    public private(set) var levels: [Float] = []
    public static let levelHistory = 256

    @ObservationIgnored private let engine: WhisperStreamingEngine
    @ObservationIgnored private let capture: any WhisperInputCapturing
    @ObservationIgnored private let requestPermission: @Sendable () async -> Bool
    @ObservationIgnored private let livePublishIntervalNanoseconds: UInt64
    @ObservationIgnored private var sampleContinuation: AsyncStream<Void>.Continuation?
    @ObservationIgnored private var pendingSamples: [Float] = []
    @ObservationIgnored private var sessionTask: Task<Void, Never>?
    @ObservationIgnored private var livePublishTask: Task<Void, Never>?
    @ObservationIgnored private var baseText = ""
    @ObservationIgnored private var inputDeviceID: UInt32?
    @ObservationIgnored private var receivedAudioSignal = false
    @ObservationIgnored private var onUpdate: ((String) -> Void)?
    @ObservationIgnored private var onCommand: ((WhisperInputCommand) -> Void)?

    private var dictationID: UUID?
    @ObservationIgnored private var measurement: Task<Void, Never>?
    @ObservationIgnored private var measurementID: UUID?
    @ObservationIgnored private var measured: (String, ProsodyFeatures, ContinuousClock.Instant)?
    public func clearMeasurement() {
        measurement?.cancel()
        measurement = nil
        measurementID = nil
        measured = nil
    }

    public func takeMeasurement(for text: String) -> ProsodyFeatures? {
        defer { clearMeasurement() }
        guard let (original, features, expiry) = measured, expiry > .now, original == text else { return nil }
        return features
    }

    private func analyze(_ samples: [Float], id: UUID, text: String) {
        measurementID = id
        measurement = Task.detached(priority: .utility) { [weak self] in
            guard let features = ProsodyAnalyzer.analyze(samples, text: text), !Task.isCancelled else { return }
            await self?.accept(features, id: id, text: text)
        }
    }

    private func accept(_ features: ProsodyFeatures, id: UUID, text: String) {
        guard measurementID == id else { return }
        measured = (text, features, .now + .seconds(90))
        Task { [weak self] in
            try? await Task.sleep(for: .seconds(90))
            if self?.measurementID == id { self?.clearMeasurement() }
        }
    }
    public var isDictating: Bool { dictationID != nil }
    /// The HOL Terminal's live session holds the microphone (not a chat dictation). Each view stops only its own.
    public var isTerminalSession: Bool { isActive && !isDictating }
    @ObservationIgnored private var takeAudio: [Float] = []
    @ObservationIgnored private var onDictated: (@MainActor (String) -> Void)?
    @ObservationIgnored private var previewTask: Task<Void, Never>?
    /// The shortest pause between two live passes over a dictation. A pass also waits half as long as the last one took,
    /// so live text leaves Whisper's processors idle a third of the time.
    @ObservationIgnored private var previewPause: Duration = .seconds(1)
    @ObservationIgnored private var frames: AsyncStream<WhisperInputFrame>.Continuation?
    @ObservationIgnored private var deadline: Task<Void, Never>?
    @ObservationIgnored private var inputWatch: Task<Void, Never>?
    @ObservationIgnored private var dictationTimeout: Duration = .seconds(120)
    /// How long a mic has to deliver its first audio. A Bluetooth headset switching to its mic profile,
    /// or one another app just released, can take several seconds (paired trial, 2026-12-14).
    public static let firstAudioGrace: Duration = .seconds(8)
    @ObservationIgnored private var audioGrace: Duration = WhisperInputController.firstAudioGrace

    public init(engine: WhisperStreamingEngine = WhisperStreamingEngine()) {
        self.engine = engine
        self.capture = WhisperMicrophoneCapture()
        self.requestPermission = Self.requestMicrophonePermission
        self.livePublishIntervalNanoseconds = 3_000_000_000
    }

    init(engine: WhisperStreamingEngine,
         capture: any WhisperInputCapturing,
         requestPermission: @escaping @Sendable () async -> Bool,
         livePublishIntervalNanoseconds: UInt64 = 3_000_000_000,
         dictationTimeout: Duration = .seconds(120),
         firstAudioGrace: Duration = WhisperInputController.firstAudioGrace,
         previewPause: Duration = .seconds(1)) {
        self.previewPause = previewPause
        self.dictationTimeout = dictationTimeout
        self.audioGrace = firstAudioGrace
        self.engine = engine
        self.capture = capture
        self.requestPermission = requestPermission
        self.livePublishIntervalNanoseconds = livePublishIntervalNanoseconds
    }

    public func setInputDevice(_ deviceID: UInt32?) {
        let changed = inputDeviceID != deviceID
        if changed { clearMeasurement() }
        inputDeviceID = deviceID
        if isDictating {
            if changed && state == .recording { endDictation(.failed(WhisperInputError.inputChanged.localizedDescription)) }
            return
        }
        guard state == .recording else { return }
        do {
            try capture.setInputDevice(deviceID)
        } catch {
            state = .failed(error.localizedDescription)
            capture.stop()
            sampleContinuation?.finish()
            sampleContinuation = nil
        }
    }

    public var isActive: Bool { state.isActive }

    public var failureMessage: String? {
        guard case let .failed(message) = state else { return nil }
        guard message == WhisperInputError.noAudioSignal.errorDescription else { return message }
        return message + " " + diagnostics.summary
    }

    /// ChatView shows `transcript` while the user speaks (the user, 2026-12-21) and receives the final text once.
    /// If a take fails after words were shown, those words are handed over: what the user saw is never lost.
    public func startDictation(analyzeVoice: Bool = false, onFinal: @escaping @MainActor (String) -> Void) {
        guard !isActive else { return }
        sessionTask?.cancel()
        let id = UUID()
        clearMeasurement()
        if analyzeVoice { measurementID = id }
        dictationID = id
        transcript = ""
        sureWords = 0
        takeAudio = []
        onDictated = onFinal
        state = .starting
        diagnostics = WhisperInputDiagnostics(selectedDeviceID: inputDeviceID)
        levels = []
        armDeadline(id, after: dictationTimeout)
        sessionTask = Task { [weak self] in
            guard let self, self.dictationID == id else { return }
            do {
                guard await requestPermission() else { throw WhisperInputError.permissionDenied }
                try Task.checkCancellation()
                switch await engine.state {
                case .idle, .failed: try await engine.load()
                default: break
                }
                guard dictationID == id else { return }
                // Finish drains frames delivered before Stop, including the last audio tap.
                let stream = AsyncStream<WhisperInputFrame>.makeStream(bufferingPolicy: .bufferingOldest(128))
                frames = stream.continuation
                let sink = stream.continuation
                try capture.start(inputDeviceID: inputDeviceID) { [weak self] frame in
                    if case .dropped = sink.yield(frame) {
                        Task { @MainActor [weak self] in
                            guard let self, self.dictationID == id else { return }
                            self.endDictation(.failed("Audio capture fell behind. Try a shorter message."))
                        }
                    }
                }
                state = .recording
                armDeadline(id, after: dictationTimeout)
                watchInput(id)
                showWords(id)
                for await frame in stream.stream {
                    guard dictationID == id else { return }
                    diagnostics.record(frame)
                    levels.append(frame.rawPeak)
                    if levels.count > Self.levelHistory { levels.removeFirst(levels.count - Self.levelHistory) }
                    if frame.conversionFailed { throw WhisperInputError.unsupportedInputFormat }
                    guard takeAudio.count + frame.samples.count <= 120 * 16_000 else { throw WhisperInputError.timedOut }
                    takeAudio.append(contentsOf: frame.samples)
                }
                guard dictationID == id, state == .stopping else { return }
                guard takeAudio.contains(where: { abs($0) > 0.00001 }) else { throw WhisperInputError.noAudioSignal }
                previewTask?.cancel()
                let text = try await engine.dictate(takeAudio)
                guard dictationID == id else { return }
                if measurementID == id && diagnostics.conversionFailureCount == 0 {
                    analyze(takeAudio, id: id, text: text)
                }
                endDictation(.idle)
                onFinal(text)
            } catch {
                guard dictationID == id else { return }
                if case WhisperInputError.noSpeech = error { transcript = "" }  // the whole take holds no words: live ones were noise
                endDictation(.failed(error.localizedDescription))
            }
        }
    }

    /// Live words: passes over the audio since the last settled part. A part is settled at a quiet moment once it is
    /// long, so a pass stays short. Stop still transcribes the whole take, and that text replaces this one.
    private func showWords(_ id: UUID) {
        previewTask = Task { [weak self] in
            var settled = "", from = 0, seen = 0, empty = 0
            var pause = self?.previewPause ?? .seconds(1)
            while !Task.isCancelled {
                do { try await Task.sleep(for: pause) } catch { return }
                guard let self, dictationID == id, state == .recording else { return }
                pause = previewPause
                guard takeAudio.count > seen, takeAudio[from...].contains(where: { abs($0) > 0.00001 }) else { continue }
                seen = takeAudio.count
                let open = Array(takeAudio[from...]), cut = Dictation.quietCut(open)
                let began = ContinuousClock.now
                var shown = settled, heardNothing = false
                for (n, part) in (cut.map { [Array(open[..<$0]), Array(open[$0...])] } ?? [open]).enumerated() {
                    do { shown = Dictation.appending(try await engine.dictate(part), to: shown) }
                    catch WhisperInputError.noSpeech { heardNothing = cut == nil }
                    catch { return }  // the live view stops; the take goes on, and Stop reports a real failure
                    guard !Task.isCancelled, dictationID == id else { return }
                    if cut != nil, n == 0 { settled = shown }
                }
                empty = heardNothing ? empty + 1 : 0
                if empty != 1 {  // one pass that hears nothing keeps the words shown; a second clears them as noise
                    sureWords = Dictation.agreed(shown, with: transcript)
                    transcript = shown  // both parts at once: words on screen never disappear at a cut
                }
                if let cut { from += cut }
                pause = max(previewPause, (ContinuousClock.now - began) / 2)
            }
        }
    }

    // Some unplugged inputs silently stop producing frames without a route change.
    private func watchInput(_ id: UUID) {
        inputWatch = Task { [weak self] in
            var previous = 0
            var interval = self?.audioGrace ?? .seconds(3)  // the first audio may be slow to arrive; after it, 3 s of none means it stopped
            while !Task.isCancelled {
                do { try await Task.sleep(for: interval) } catch { return }
                guard let self, dictationID == id, state == .recording else { return }
                let count = diagnostics.tapCallbackCount
                guard count > previous else {
                    endDictation(.failed(WhisperInputError.noAudioSignal.localizedDescription))
                    return
                }
                previous = count
                interval = .seconds(3)
            }
        }
    }

    private func armDeadline(_ id: UUID, after duration: Duration) {
        deadline?.cancel()
        deadline = Task { [weak self] in
            do { try await Task.sleep(for: duration) } catch { return }
            guard let self, dictationID == id else { return }
            endDictation(.failed(WhisperInputError.timedOut.localizedDescription))
        }
    }

    public func cancelDictation() {
        if isDictating { endDictation(.idle) }
    }

    private func endDictation(_ result: WhisperInputState) {
        let shown = transcript, deliver = onDictated
        sureWords = 0
        onDictated = nil
        previewTask?.cancel()
        previewTask = nil
        takeAudio = []
        dictationID = nil
        inputWatch?.cancel()
        inputWatch = nil
        deadline?.cancel()
        deadline = nil
        sessionTask?.cancel()
        sessionTask = nil
        capture.stop()
        frames?.finish()
        frames = nil
        state = result
        if case .failed = result, !shown.isEmpty { deliver?(shown) }
    }

    public func toggle(baseText: String,
                       onUpdate: @escaping (String) -> Void,
                       onCommand: @escaping (WhisperInputCommand) -> Void) {
        guard !isDictating, state != .starting else { return }
        if isActive {
            stop()
        } else {
            start(baseText: baseText, onUpdate: onUpdate, onCommand: onCommand)
        }
    }

    public func start(baseText: String,
                      onUpdate: @escaping (String) -> Void,
                      onCommand: @escaping (WhisperInputCommand) -> Void) {
        guard !isActive else { return }
        self.baseText = baseText
        self.transcript = ""
        self.diagnostics = WhisperInputDiagnostics(selectedDeviceID: inputDeviceID)
        self.receivedAudioSignal = false
        self.pendingSamples.removeAll(keepingCapacity: true)
        self.onUpdate = onUpdate
        self.onCommand = onCommand
        state = .starting

        sessionTask?.cancel()
        sessionTask = Task { [weak self] in
            await self?.runSession()
        }
    }

    public func stop() {
        if let id = dictationID {
            if state == .starting { cancelDictation(); return }
            guard state == .recording else { return }
            state = .stopping
            inputWatch?.cancel()
            capture.stop()
            frames?.finish()
            frames = nil
            armDeadline(id, after: min(dictationTimeout, .seconds(45)))
            return
        }
        guard isActive else { return }
        if state == .starting {
            sessionTask?.cancel()
            sessionTask = nil
            livePublishTask?.cancel()
            livePublishTask = nil
            capture.stop()
            sampleContinuation?.finish()
            sampleContinuation = nil
            pendingSamples.removeAll(keepingCapacity: false)
            state = .idle
            return
        }
        guard state == .recording else { return }
        state = .stopping
        livePublishTask?.cancel()
        livePublishTask = nil
        capture.stop()
        sampleContinuation?.finish()
        sampleContinuation = nil
    }

    public func cancel() {
        if isDictating { cancelDictation(); return }
        sessionTask?.cancel()
        sessionTask = nil
        livePublishTask?.cancel()
        livePublishTask = nil
        sampleContinuation?.finish()
        sampleContinuation = nil
        pendingSamples.removeAll(keepingCapacity: false)
        capture.stop()
        Task { await engine.reset() }
        state = .idle
        transcript = ""
        onUpdate = nil
        onCommand = nil
    }

    private func finishStreaming() {
        capture.stop()
        livePublishTask?.cancel()
        livePublishTask = nil
        sampleContinuation = nil
        pendingSamples.removeAll(keepingCapacity: false)
        sessionTask = nil
        if state == .starting || state == .stopping { state = .idle }
    }

    private func runSession() async {
        defer {
            // A cancelled terminal attempt no longer owns the shared microphone.
            if !Task.isCancelled { finishStreaming() }
        }

        do {
            let granted = await requestPermission()
            guard !Task.isCancelled else { return }
            guard granted else { throw WhisperInputError.permissionDenied }

            let engineState = await engine.state
            if case .idle = engineState {
                try await engine.load()
            } else if case .failed = engineState {
                try await engine.load()
            } else {
                await engine.reset()
            }
            guard !Task.isCancelled, state == .starting else { return }

            let stream = AsyncStream<Void>(bufferingPolicy: .bufferingNewest(1)) { continuation in
                sampleContinuation = continuation
            }
            try capture.start(inputDeviceID: inputDeviceID) { [weak self] frame in
                Task { @MainActor [weak self] in
                    guard self?.isDictating == false else { return }
                    self?.diagnostics.record(frame)
                    if frame.samples.contains(where: { abs($0) > 0.00001 }) {
                        self?.receivedAudioSignal = true
                    }
                    if !frame.samples.isEmpty {
                        self?.pendingSamples.append(contentsOf: frame.samples)
                        self?.sampleContinuation?.yield(())
                    }
                }
            }
            state = .recording
            startLivePublishTimer()

            for await _ in stream {
                guard !Task.isCancelled else { return }
                let samples = pendingSamples
                pendingSamples.removeAll(keepingCapacity: true)
                guard !samples.isEmpty else { continue }
                if let snapshot = try await engine.push(samples: samples) {
                    try Task.checkCancellation()
                    receive(snapshot)
                }
            }

            guard !Task.isCancelled else { return }
            guard receivedAudioSignal else { throw WhisperInputError.noAudioSignal }
            if let snapshot = try await engine.push(samples: [], finalize: true) {
                try Task.checkCancellation()
                receive(snapshot)
            }
            try Task.checkCancellation()
            state = .idle
        } catch is CancellationError {
            // Cancellation is the ordinary path for stopping before the microphone starts.
        } catch {
            guard !Task.isCancelled else { return }
            capture.stop()
            sampleContinuation = nil
            state = .failed(error.localizedDescription)
        }
    }

    private func receive(_ snapshot: WhisperStreamSnapshot) {
        transcript = snapshot.text
        guard snapshot.isFinal else {
            onUpdate?(composedText(snapshot.text))
            return
        }

        // Voice commands are interpreted only after the stream has finalized. The controller
        // transitions to idle before invoking the callback, so Send/Delete can never fire while
        // the recording state is active.
        state = .idle
        if let command = WhisperInputCommand.parse(snapshot.text) {
            onCommand?(command)
        } else {
            onUpdate?(composedText(snapshot.text))
        }
    }

    /// Republishes the latest non-final transcript on a predictable cadence while the
    /// microphone remains active. This keeps a completed Whisper preview visible even when
    /// the next native inference callback is slower than the user's speech. It never finalizes
    /// the engine or interprets commands; Stop remains the only finalization boundary.
    private func startLivePublishTimer() {
        livePublishTask?.cancel()
        let interval = livePublishIntervalNanoseconds
        livePublishTask = Task { [weak self] in
            while !Task.isCancelled {
                do {
                    try await Task.sleep(nanoseconds: interval)
                } catch {
                    return
                }
                guard let self, self.state == .recording else { return }
                let spoken = self.transcript.trimmingCharacters(in: .whitespacesAndNewlines)
                guard !spoken.isEmpty else { continue }
                self.onUpdate?(self.composedText(spoken))
            }
        }
    }

    private func composedText(_ spoken: String) -> String {
        let spoken = spoken.trimmingCharacters(in: .whitespacesAndNewlines)
        let prefix = baseText.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !prefix.isEmpty else { return spoken }
        guard !spoken.isEmpty else { return prefix }
        return prefix + (baseText.hasSuffix(" ") ? "" : " ") + spoken
    }

    private static func requestMicrophonePermission() async -> Bool {
        if AVAudioApplication.shared.recordPermission == .granted { return true }
        return await withCheckedContinuation { continuation in
            AVAudioApplication.requestRecordPermission { granted in
                continuation.resume(returning: granted)
            }
        }
    }
}

/// Converts the system microphone stream to the 16 kHz mono Float32 contract expected by the
/// native bridge. The converter runs on AVAudioEngine's tap queue; only finished sample arrays
/// cross back to the main actor.
/// The microphone capture's engine-restart decisions, apart from the hardware so they can be tested.
/// A restart belongs to the take that asked for it, has a budget per take, and may follow the same
/// microphone to a new device ID but never switch to another one (code review, 2026-12-14).
struct CaptureRestartPolicy {
    /// Restarts allowed in one take, so a device that keeps changing cannot loop.
    static let maximumRestarts = 3
    private(set) var take = 0
    private(set) var restarts = 0

    mutating func begin() -> Int {
        take += 1
        restarts = 0
        return take
    }

    func isCurrent(_ take: Int) -> Bool { take == self.take }

    mutating func restart(for take: Int, active: Bool, running: Bool) -> Bool {
        guard isCurrent(take), active, !running, restarts < Self.maximumRestarts else { return false }
        restarts += 1
        return true
    }

    /// A Bluetooth headset can come back under a new device ID; it is the same microphone only if its UID matches.
    static func mayFollow(from original: String?, to current: String?) -> Bool {
        guard let original else { return false }
        return original == current
    }
}

private final class WhisperMicrophoneCapture: WhisperInputCapturing, @unchecked Sendable {
    private let audioEngine = AVAudioEngine()
    private let outputFormat = AVAudioFormat(standardFormatWithSampleRate: 16_000, channels: 1)!
    private var converter: AVAudioConverter?
    private var active = false
    private var deviceID = AudioDeviceID(kAudioObjectUnknown)
    private var deviceUID: String?
    private var onFrame: WhisperInputFrameHandler?
    private var configurationObserver: NSObjectProtocol?
    private var policy = CaptureRestartPolicy()

    func start(inputDeviceID: UInt32?, onFrame: @escaping WhisperInputFrameHandler) throws {
        guard let deviceID = inputDeviceID ?? Self.availableInputDevice() else {
            throw WhisperInputError.noInputDevice
        }
        self.deviceID = deviceID
        deviceUID = Self.uid(of: deviceID)
        self.onFrame = onFrame
        let take = policy.begin()
        // A Bluetooth headset switches to its headset profile when its mic opens. If that switch lands just
        // after start, the engine stops itself and posts a configuration change; without a restart the take
        // gets no audio at all (3 of 10, then 4 of 6 spaced takes on 2026-12-14, each logged as "iounit
        // configuration changed > stopping the engine").
        configurationObserver = NotificationCenter.default.addObserver(
            forName: .AVAudioEngineConfigurationChange, object: audioEngine, queue: .main
        ) { [weak self] _ in self?.configurationChanged(take) }
        do {
            try begin(deviceID: deviceID, onFrame: onFrame)
        } catch {
            removeConfigurationObserver()
            throw error
        }
    }

    private func configurationChanged(_ take: Int) {
        guard policy.restart(for: take, active: active, running: audioEngine.isRunning) else { return }
        DispatchQueue.main.asyncAfter(deadline: .now() + 0.2) { [weak self] in
            guard let self, self.policy.isCurrent(take), self.active, !self.audioEngine.isRunning,
                  let onFrame = self.onFrame else { return }
            self.audioEngine.inputNode.removeTap(onBus: 0)
            self.converter = nil
            do {
                try self.begin(deviceID: self.deviceID, onFrame: onFrame)
            } catch {
                // The same headset may be back under a new device ID; another microphone is never taken instead.
                if let current = Self.availableInputDevice(), current != self.deviceID,
                   CaptureRestartPolicy.mayFollow(from: self.deviceUID, to: Self.uid(of: current)),
                   (try? self.begin(deviceID: current, onFrame: onFrame)) != nil {
                    self.deviceID = current
                }
                // Otherwise no frames arrive, and the controller reports that the mic sent no audio.
            }
        }
    }

    private func removeConfigurationObserver() {
        if let configurationObserver { NotificationCenter.default.removeObserver(configurationObserver) }
        configurationObserver = nil
    }

    private func begin(deviceID: AudioDeviceID, onFrame: @escaping WhisperInputFrameHandler) throws {
        let input = audioEngine.inputNode
        guard let audioUnit = input.audioUnit else {
            throw WhisperInputError.noInputDevice
        }
        var inputEnabled: UInt32 = 1
        let inputStatus = AudioUnitSetProperty(
            audioUnit,
            kAudioOutputUnitProperty_EnableIO,
            kAudioUnitScope_Input,
            1,
            &inputEnabled,
            UInt32(MemoryLayout<UInt32>.size)
        )
        guard inputStatus == noErr else {
            throw WhisperInputError.captureFailed("Aura could not enable the microphone input bus (status " + String(inputStatus) + ").")
        }
        try setCurrentDevice(deviceID, on: audioUnit)
        let inputFormat = input.outputFormat(forBus: 0)
        guard inputFormat.sampleRate > 0, inputFormat.channelCount > 0 else {
            throw WhisperInputError.unsupportedInputFormat
        }
        guard let converter = AVAudioConverter(from: inputFormat, to: outputFormat) else {
            throw WhisperInputError.converterUnavailable
        }
        converter.downmix = true
        self.converter = converter

        input.installTap(onBus: 0, bufferSize: 2_048, format: inputFormat) { [weak self] buffer, _ in
            guard let self else { return }
            let samples = self.convert(buffer)
            onFrame(WhisperInputFrame(
                deviceID: deviceID,
                rawFrameLength: Int(buffer.frameLength),
                sampleRate: buffer.format.sampleRate,
                channelCount: Int(buffer.format.channelCount),
                rawPeak: Self.peak(in: buffer),
                samples: samples ?? [],
                conversionFailed: samples == nil
            ))
        }
        audioEngine.prepare()
        do {
            try audioEngine.start()
            active = true
        } catch {
            input.removeTap(onBus: 0)
            self.converter = nil
            throw WhisperInputError.captureFailed(error.localizedDescription)
        }
    }

    func setInputDevice(_ deviceID: UInt32?) throws {
        guard let targetDeviceID = deviceID ?? Self.availableInputDevice(),
              let audioUnit = audioEngine.inputNode.audioUnit else {
            throw WhisperInputError.noInputDevice
        }
        try setCurrentDevice(targetDeviceID, on: audioUnit)
        self.deviceID = targetDeviceID  // a restart keeps the device the controller chose last
        deviceUID = Self.uid(of: targetDeviceID)
    }

    func stop() {
        removeConfigurationObserver()
        onFrame = nil
        guard active else { return }
        audioEngine.inputNode.removeTap(onBus: 0)
        audioEngine.stop()
        converter?.reset()
        converter = nil
        active = false
    }

    private func convert(_ buffer: AVAudioPCMBuffer) -> [Float]? {
        if buffer.format.sampleRate == outputFormat.sampleRate,
           buffer.format.channelCount == outputFormat.channelCount,
           let channel = buffer.floatChannelData?[0] {
            return Array(UnsafeBufferPointer(start: channel, count: Int(buffer.frameLength)))
        }

        guard let converter else { return nil }
        let capacity = AVAudioFrameCount(ceil(Double(buffer.frameLength) * 16_000.0 / buffer.format.sampleRate)) + 64
        guard let output = AVAudioPCMBuffer(pcmFormat: outputFormat, frameCapacity: capacity) else { return nil }

        var supplied = false
        var error: NSError?
        _ = converter.convert(to: output, error: &error) { _, status in
            if supplied {
                status.pointee = .noDataNow
                return nil
            }
            supplied = true
            status.pointee = .haveData
            return buffer
        }
        guard error == nil, output.frameLength > 0,
              let channel = output.floatChannelData?[0] else { return nil }
        return Array(UnsafeBufferPointer(start: channel, count: Int(output.frameLength)))
    }

    private func setCurrentDevice(_ deviceID: AudioDeviceID, on audioUnit: AudioUnit) throws {
        var selectedDevice = deviceID
        let status = AudioUnitSetProperty(
            audioUnit,
            kAudioOutputUnitProperty_CurrentDevice,
            kAudioUnitScope_Global,
            0,
            &selectedDevice,
            UInt32(MemoryLayout<AudioDeviceID>.size)
        )
        guard status == noErr else {
            throw WhisperInputError.captureFailed("Aura could not select the microphone input device (status \(status)).")
        }

        var appliedDevice = AudioDeviceID(kAudioObjectUnknown)
        var size = UInt32(MemoryLayout<AudioDeviceID>.size)
        let readStatus = AudioUnitGetProperty(
            audioUnit,
            kAudioOutputUnitProperty_CurrentDevice,
            kAudioUnitScope_Global,
            0,
            &appliedDevice,
            &size
        )
        guard readStatus == noErr, appliedDevice == deviceID else {
            throw WhisperInputError.captureFailed("Aura could not verify the microphone input device binding (requested \(deviceID), applied \(appliedDevice), status \(readStatus)).")
        }
    }

    private static func peak(in buffer: AVAudioPCMBuffer) -> Float {
        let frameCount = Int(buffer.frameLength)
        let channels = Int(buffer.format.channelCount)
        guard frameCount > 0, channels > 0 else { return 0 }

        if let data = buffer.floatChannelData {
            var peak: Float = 0
            for channel in 0..<channels {
                let values = UnsafeBufferPointer(start: data[channel], count: frameCount)
                for value in values { peak = max(peak, abs(value)) }
            }
            return peak
        }

        if let data = buffer.int16ChannelData {
            var peak: Float = 0
            for channel in 0..<channels {
                let values = UnsafeBufferPointer(start: data[channel], count: frameCount)
                for value in values { peak = max(peak, abs(Float(value)) / Float(Int16.max)) }
            }
            return peak
        }

        return 0
    }

    private static func availableInputDevice() -> AudioDeviceID? {
        if let deviceID = defaultInputDevice(), hasInputChannels(deviceID) {
            return deviceID
        }

        var address = AudioObjectPropertyAddress(
            mSelector: kAudioHardwarePropertyDevices,
            mScope: kAudioObjectPropertyScopeGlobal,
            mElement: kAudioObjectPropertyElementMain
        )
        var size: UInt32 = 0
        guard AudioObjectGetPropertyDataSize(
            AudioObjectID(kAudioObjectSystemObject), &address, 0, nil, &size
        ) == noErr else { return nil }

        let count = Int(size) / MemoryLayout<AudioDeviceID>.size
        guard count > 0 else { return nil }
        var devices = [AudioDeviceID](repeating: AudioDeviceID(kAudioObjectUnknown), count: count)
        guard AudioObjectGetPropertyData(
            AudioObjectID(kAudioObjectSystemObject), &address, 0, nil, &size, &devices
        ) == noErr else { return nil }
        return devices.first(where: { hasInputChannels($0) })
    }

    private static func uid(of deviceID: AudioDeviceID) -> String? {
        var address = AudioObjectPropertyAddress(
            mSelector: kAudioDevicePropertyDeviceUID,
            mScope: kAudioObjectPropertyScopeGlobal,
            mElement: kAudioObjectPropertyElementMain
        )
        var uid: Unmanaged<CFString>?
        var size = UInt32(MemoryLayout<Unmanaged<CFString>?>.size)
        guard AudioObjectGetPropertyData(AudioObjectID(deviceID), &address, 0, nil, &size, &uid) == noErr,
              let uid else { return nil }
        return uid.takeRetainedValue() as String
    }

    private static func defaultInputDevice() -> AudioDeviceID? {
        var address = AudioObjectPropertyAddress(
            mSelector: kAudioHardwarePropertyDefaultInputDevice,
            mScope: kAudioObjectPropertyScopeGlobal,
            mElement: kAudioObjectPropertyElementMain
        )
        var deviceID = AudioDeviceID(kAudioObjectUnknown)
        var size = UInt32(MemoryLayout<AudioDeviceID>.size)
        let status = AudioObjectGetPropertyData(
            AudioObjectID(kAudioObjectSystemObject),
            &address,
            0,
            nil,
            &size,
            &deviceID
        )
        guard status == noErr, deviceID != AudioDeviceID(kAudioObjectUnknown) else { return nil }
        return deviceID
    }

    private static func hasInputChannels(_ deviceID: AudioDeviceID) -> Bool {
        var address = AudioObjectPropertyAddress(
            mSelector: kAudioDevicePropertyStreamConfiguration,
            mScope: kAudioObjectPropertyScopeInput,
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
