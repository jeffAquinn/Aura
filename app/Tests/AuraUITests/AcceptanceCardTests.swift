@testable import AuraKit
import Testing
@testable import AuraUI

@MainActor
struct AcceptanceCardTests {
    private func test(_ state: String, problem: String = "") -> AcceptanceTest {
        AcceptanceTest(state: state, digest: state == "unreadable" ? "" : String(repeating: "b", count: 64),
                       files: [.init(path: "Aura/test_wc.py", text: "assert True")], problem: problem)
    }

    @Test func saysWhatEachAnswerDoes() {
        #expect(AcceptanceCard.explanation(test("waiting")).contains("no Allow"))
        #expect(AcceptanceCard.title(test("changed")).contains("was changed"))
        #expect(AcceptanceCard.explanation(test("changed")).contains("Deny puts the approved one back"))
        #expect(!test("unreadable", problem: "It can't be read.").canAnswer)
    }

    /// The store sends nothing for a test that isn't the one on the card, and shows why an answer was refused.
    @Test func sendsOnlyTheTestOnTheCard() async {
        let store = ChatStore(items: [])
        var plan = NeoPlanState(state: "approved", digest: String(repeating: "a", count: 64), tickets: [], goalCheck: "c", expectedFailure: "e")
        plan.acceptance = test("waiting")
        var neo = NeoOrchestrationState(dispatchPolicy: "sequential", humanApprovalRequired: true, mandate: "safe",
                                        budget: nil, threads: nil, agents: [], tasks: [], events: [])
        neo.plan = plan
        store.mirrorHOLNeo(neo)
        store.setHOLSessionActive(true)
        var answers: [String] = []
        store.onAcceptance = { _, approve, note in answers.append("\(approve) \(note)"); return "Create is busy." }
        store.decideAcceptance(test("changed"), approve: true, note: "")
        #expect(answers.isEmpty && !store.decidingHOLPlan)
        store.decideAcceptance(test("waiting"), approve: false, note: "Shorter.")
        while store.decidingHOLPlan { await Task.yield() }
        #expect(answers == ["false Shorter."] && store.holPlanError == "Create is busy.")
        neo.plan?.acceptance = test("changed")
        store.mirrorHOLNeo(neo)
        #expect(store.holPlanError == nil)  // another card: the old refusal goes
    }
}
