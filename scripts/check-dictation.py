"""Offline source-contract check. Microphone and quality checks belong on the Mac."""
from pathlib import Path


def check(root):
    def read(path):
        source = root / path
        if not source.is_file():
            raise SystemExit(f"Dictation integration is missing: {path}")
        return source.read_text(encoding="utf-8")

    def require(label, source, *parts):
        for part in parts:
            if part not in source:
                raise SystemExit(f"{label}: missing {part!r}")

    ui = read("app/Sources/AuraUI/ChatView.swift")
    app = read("app/Sources/Aura/AuraApp.swift")
    capture = read("app/Sources/AuraKit/WhisperInput.swift")
    engine = read("app/Sources/AuraKit/Whisper.swift")
    store = read("app/Sources/AuraKit/ChatStore.swift")
    package = read("scripts/build-app.sh")
    native = read("scripts/build-whisper-native.sh")
    require("Host", app, "WhisperInputController()", "speechInput: speechInput", "setInputDevice(")
    require("Packaging", package, "AuraSourceRevision", "NSMicrophoneUsageDescription", "build-whisper-native.sh",
            "Contents/Frameworks/libaura_whisper_bridge.dylib")
    require("Local build", native, "-DWHISPER_CURL=OFF", "-DWHISPER_BUILD_SERVER=OFF")
    require("Microphone", capture, "AVAudioApplication.requestRecordPermission", "input.installTap",
            "removeTap(onBus:", "audioEngine.stop()")
    require("Local recognizer", engine, "WhisperNativeBridge(libraryURL:", "WhisperModelLocator.mediumModelURL",
            'symbol("aura_whisper_push"', "binding.push(samples:")
    require("Composer", ui, "InputBar(store: store, speechInput: speechInput)", "guard canSend, !speechIsActive",
            "store.send(draft")
    flow = read("app/Sources/AuraKit/Dictation.swift")
    require("Draft insertion", flow, "Dictation", "appending")
    require("Finalization", capture, "startDictation(", "engine.dictate(takeAudio)", "onFinal(text)", "cancelDictation(")
    require("Local decode", flow, "extension WhisperStreamingEngine", "finalize: true", "defer { reset() }")
    require("Panel close", app, "speechInput.cancelDictation()")
    require("Session invalidation", store, "dictationContext = UUID()", "func newConversation()")
    require("Chat isolation", ui, "guard context == store.dictationContext", "cancelDictation(", "Cancel dictation")
    require("Capture cleanup", capture, "capture.stop()", "frames?.finish()", "dictationID == id", "armDeadline(")
    # 2026-12-14: a Bluetooth profile switch can stop the engine just after start; without this restart the
    # whole take gets no audio (7 of 16 spaced takes before the fix, 0 of 8 after).
    require("Engine restart", capture, ".AVAudioEngineConfigurationChange", "configurationChanged(take)",
            "CaptureRestartPolicy.mayFollow", "policy.isCurrent(take)", "removeConfigurationObserver()",
            "self.deviceID = targetDeviceID")
    for path in (capture, flow):
        for forbidden in ("URLSession", "AVAudioFile(", "SFSpeechRecognizer(", "write(to:"):
            if forbidden in path:
                raise SystemExit(f"Unexpected audio transport or storage: {forbidden}")
    handler = ui.partition("private func toggleSpeech()")[2].partition("\n}")[0]
    require("Final draft callback", handler, "speechInput.startDictation(", "draft =", "Dictation.appending(words")
    for unsafe in ("onCommand:", "send()", ".send(", 'draft = ""'):
        if unsafe in handler:
            raise SystemExit(f"Dictation must only edit the draft: found {unsafe!r}")
    print("PASS: local Whisper packaging, microphone, composer and draft wiring (source only)")


if globals().get("__name__") == "__main__" or globals().get("name") == "main":
    script = globals().get("__file__")
    check(Path(script).absolute().parents[1] if script else Path("Aura"))
