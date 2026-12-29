import AppKit
import Testing
@testable import AuraUI

@MainActor
struct BriefQuitTests {
    @Test func menuQuitPreservesEditsUntilConfirmedAndDismissed() {
        let guardrail = BriefQuitGuard()
        var quits = 0
        guardrail.beginBrief()
        guardrail.hasEdits = true
        guardrail.menuQuit { quits += 1 }
        #expect(guardrail.menuState == .asking)
        #expect(quits == 0)
        guardrail.keepEditing()
        #expect(guardrail.menuState == .idle && guardrail.hasEdits)
        guardrail.menuQuit { quits += 1 }
        guardrail.discardAndQuit()
        guardrail.menuQuit { quits += 1 }
        #expect(guardrail.menuState == .dismissing && quits == 0)
        guardrail.didDismiss()
        guardrail.didDismiss()
        #expect(quits == 1 && !guardrail.hasEdits)
    }

    @Test func normalCloseAfterCancelDoesNotQuit() {
        let guardrail = BriefQuitGuard()
        guardrail.beginBrief()
        guardrail.hasEdits = true
        guardrail.menuQuit { Issue.record("A cancelled quit leaked into Close") }
        guardrail.keepEditing()
        guardrail.didDismiss()
        var quits = 0
        guardrail.menuQuit { quits += 1 }
        #expect(quits == 1)
    }

    @Test func cleanBriefNeedsNoPrompt() {
        let guardrail = BriefQuitGuard()
        guardrail.beginBrief()
        var quits = 0
        guardrail.menuQuit { quits += 1 }
        #expect(guardrail.menuState == .dismissing)
        guardrail.didDismiss()
        #expect(quits == 1)
    }

    @Test func keepEditingDoesNotBeginCleanup() {
        let guardrail = BriefQuitGuard()
        guardrail.hasEdits = true
        var prompts = 0
        var cleanups = 0
        let result = guardrail.request(systemQuit: false, discard: {
            prompts += 1
            return false
        }, proceed: {
            cleanups += 1
            return .terminateNow
        })
        #expect(result == .terminateCancel)
        #expect(guardrail.hasEdits)
        #expect(prompts == 1 && cleanups == 0)
    }

    @Test func onlyOrdinaryDirtyQuitAsksAndCleanupKeepsItsOwnReply() {
        for dirty in [false, true] {
            for system in [false, true] {
                let guardrail = BriefQuitGuard()
                guardrail.hasEdits = dirty
                var prompts = 0
                var cleanups = 0
                let result = guardrail.request(systemQuit: system, discard: {
                    #expect(cleanups == 0)
                    prompts += 1
                    return true
                }, proceed: {
                    cleanups += 1
                    return .terminateLater
                })
                #expect(result == .terminateLater)
                #expect(prompts == (dirty && !system ? 1 : 0))
                #expect(cleanups == 1)
            }
        }
    }
}
