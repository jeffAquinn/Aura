// Interactive owner authentication for the local hold command. No server, IPC or privilege changes.
import Foundation
import LocalAuthentication

let reasons = [
    "flag": "Place the selected file on hold in Aura",
    "list": "View the private Aura hold list",
    "release": "Release the selected Aura hold",
    "trust-records": "Take Aura's records of file use as complete again"
]
guard CommandLine.arguments.count == 2, let reason = reasons[CommandLine.arguments[1]],
      isatty(STDIN_FILENO) == 1, isatty(STDOUT_FILENO) == 1 else { exit(1) }
let context = LAContext()
context.touchIDAuthenticationAllowableReuseDuration = 0
guard context.canEvaluatePolicy(.deviceOwnerAuthentication, error: nil) else { exit(1) }
context.evaluatePolicy(.deviceOwnerAuthentication, localizedReason: reason) { success, _ in
    exit(success ? 0 : 1)
}
dispatchMain()
