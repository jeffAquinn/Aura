import Foundation
import Testing
@testable import AuraKit

@Suite struct PlanTests {
    @Test func planIntentIsOptionalAndReadable() throws {
        let json = #"{"goal":"Report","steps":[],"intent":{"summary":"Keep edits traceable","coverage":{}}}"#
        let decoder = JSONDecoder()
        #expect(try decoder.decode(PlanProposal.self, from: Data(json.utf8)).intent?.summary == "Keep edits traceable")
        #expect(try decoder.decode(PlanProposal.self, from: Data(Self.planJSON.utf8)).intent == nil)
    }

    static let planJSON = #"""
    {"goal": "Write a note on tides", "replaces": {"id": "p-1a2b3c4d", "goal": "Old plan"},
     "steps": [{"id": "s1", "does": "Find notes", "tool": "search_vault", "after": [], "done_when": "listed"},
               {"id": "s2", "does": "Draft", "tool": "think", "after": ["s1"], "done_when": "a draft"}]}
    """#

    @Test func theLiveStreamsPlanCardDecodes() {
        var parser = SSEParser()
        let lines = ["event: approval", "data: {\"actions\": [{\"tool\": \"make_plan\", \"description\": \"Start this plan?\", \"plan\": \(Self.planJSON.replacingOccurrences(of: "\n", with: " "))}], \"approval_id\": \"a-9\"}"]
        let events = lines.compactMap { parser.feed($0) }
        guard case let .approval(actions)? = events.first else { Issue.record("no approval event: \(events)"); return }
        let plan = try? #require(actions.first?.plan)
        #expect(plan?.steps.map(\.doneWhen) == ["listed", "a draft"])
        #expect(plan?.steps[1].after == ["s1"] && plan?.replaces?.goal == "Old plan")
    }

    @Test func theCardShownAgainAfterARestartDecodesToo() throws {
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        let json = #"{"tool": "make_plan", "description": "Start this plan?", "plan": "# + Self.planJSON + "}"
        let action = try decoder.decode(PendingAction.self, from: Data(json.utf8))
        #expect(action.plan?.steps.first?.doneWhen == "listed")
    }

    @Test func aCardDuringAPlanNamesItsStepOnBothPaths() throws {
        let step = #"{"plan": "p-1", "goal": "Tides", "step": "s2", "index": 2, "total": 3, "does": "Save the note"}"#
        var parser = SSEParser()
        let lines = ["event: approval", #"data: {"actions": [{"tool": "write_file", "description": "write", "step": "# + step + "}], \"approval_id\": \"a-9\"}"]
        guard case let .approval(actions)? = lines.compactMap({ parser.feed($0) }).first else { Issue.record("no approval"); return }
        #expect(actions.first?.step == PlanStepRef(plan: "p-1", goal: "Tides", step: "s2", index: 2, total: 3, does: "Save the note"))
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        let restored = try decoder.decode(PendingAction.self, from: Data((#"{"tool": "write_file", "description": "write", "step": "# + step + "}").utf8))
        #expect(restored.step?.index == 2 && restored.step?.does == "Save the note")
    }

    @Test func otherCardsHaveNoPlanAndOlderServersStillDecode() throws {
        let action = try JSONDecoder().decode(PendingAction.self, from: Data(#"{"tool": "write_file", "description": "x"}"#.utf8))
        #expect(action.plan == nil && action.step == nil)
        let null = try JSONDecoder().decode(PendingAction.self, from: Data(#"{"tool": "write_file", "description": "x", "plan": null}"#.utf8))
        #expect(null.plan == nil)
    }

    @Test func theRunningPlanDecodesAndKnowsItsCurrentStep() throws {
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        let json = #"{"plan": {"id": "p-1", "goal": "Tides", "done": 1, "total": 3, "steps": [{"id": "s1", "does": "a", "status": "done"}, {"id": "s2", "does": "b", "status": "running"}, {"id": "s3", "does": "c", "status": "pending"}]}}"#
        let plan = try #require(try decoder.decode(ActivePlanReply.self, from: Data(json.utf8)).plan)
        #expect(plan.current?.id == "s2" && plan.done == 1)
        #expect(try decoder.decode(ActivePlanReply.self, from: Data(#"{"plan": null}"#.utf8)).plan == nil)
    }

    /// The Creative Process T4, T7 and T8: what a plan's check proved, what no tool covers, and a
    /// plan that stopped itself.
    @Test func theRunningPlanCarriesChecksGapsAndAStoppedPlan() throws {
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        let json = #"""
        {"plan": {"id": "p-1", "goal": "Tides", "done": 1, "total": 2, "criteria_passed": 1, "criteria_total": 2, "replans": 1,
                  "state": "running", "escalated": "",
                  "steps": [{"id": "s1", "does": "a", "status": "done", "check": "passed"},
                            {"id": "s2", "does": "b", "status": "failed", "check": "failed"}],
                  "gaps": [{"name": "chart_maker", "why": "draw the chart", "choice": ""},
                           {"name": "pdf_export", "why": "export it", "choice": "skip"}]},
         "escalated": null}
        """#
        let plan = try #require(try decoder.decode(ActivePlanReply.self, from: Data(json.utf8)).plan)
        #expect(plan.steps.map(\.checkMark) == ["✓", "✗"] && plan.replans == 1)
        #expect(plan.openGaps.map(\.name) == ["chart_maker"] && plan.gaps.count == 2)
        let stopped = #"{"plan": null, "escalated": {"id": "p-2", "goal": "Tides", "done": 0, "total": 1, "escalated": "you denied write_file for step s1", "steps": [{"id": "s1", "does": "a", "status": "failed"}]}}"#
        let reply = try decoder.decode(ActivePlanReply.self, from: Data(stopped.utf8))
        #expect(reply.plan == nil && reply.escalated?.escalated == "you denied write_file for step s1")
        #expect(reply.escalated?.steps.first?.checkMark == "" && reply.escalated?.gaps.isEmpty == true)  // an older step shape still decodes
    }
}
