import Foundation
import Testing
@testable import AuraKit

/// HOL Choice 1 · Goal and Blueprint (Aura/docs/specs/hol-blueprint-design.md, approved by Aura 2026-12-03).
@MainActor
struct HOLBlueprintTests {
    static let proposal = Data("""
    {"kind": "Fix", "goal": "Fix the login test", "tasks": ["Reproduce", "Fix"],
     "skills": ["diagnosing_bugs"], "gaps": [{"name": "graph_analysis", "why": "map the graph"}],
     "source": "", "proposed_by": "model"}
    """.utf8)

    @Test func theServersProposalDecodes() throws {
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        let blueprint = try decoder.decode(NeoBlueprint.self, from: Self.proposal)
        #expect(blueprint.kind == "Fix" && blueprint.proposedBy == "model" && blueprint.gaps.first?.name == "graph_analysis")
        #expect(blueprint.activeSkill == nil)
    }

    /// Gather & Curate (2026-12-04): the seventh kind, and a plain match that found no kind says so.
    @Test func gatherAndCurateIsAKindAndAnUnmatchedGoalIsNamed() throws {
        #expect(NeoBlueprint.kinds.last == "Gather & Curate" && NeoBlueprint.kinds.count == 7)
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        let unmatched = try decoder.decode(NeoBlueprint.self, from: Data("""
        {"kind": "Build", "goal": "Hello", "proposed_by": "match", "unmatched": true}
        """.utf8))
        #expect(unmatched.unmatched && unmatched.proposedByNote?.contains("No kind matched") == true)
        // Code review 2026-12-04: once the user picks a kind, the note asking them to choose goes.
        let store = HOLStore { HOLMutableTransport(nextOverview: holTestOverview()) }
        store.blueprint = unmatched
        store.setBlueprintKind("Write")
        #expect(store.blueprint?.unmatched == false && store.blueprint?.proposedByNote?.contains("No kind") != true)
        let matched = try decoder.decode(NeoBlueprint.self, from: Self.proposal)
        #expect(!matched.unmatched && matched.proposedByNote == "Proposed by Aura.")
    }

    /// 2026-12-04: opening the HOL window loads Aura's startup model, so Choice 1's proposal doesn't wait.
    @Test func openingTheChoicesLoadsTheStartupModel() async {
        let transport = HOLMutableTransport(nextOverview: holTestOverview())
        let store = HOLStore { transport }
        await store.prepareModel()
        #expect(transport.startupPrepares == 1)
    }

    @Test func theStartRequestCarriesTheBlueprintOnlyForNeo() throws {
        let blueprint = NeoBlueprint(kind: "Fix", goal: "Fix it", tasks: ["Fix"], skills: ["diagnosing_bugs"])
        let launch = try NeoSessionLaunch(engine: "claude", decision: .launched)
        let model = ModelChoice(provider: "ollama", model: "qwen")
        let sent = try JSONSerialization.jsonObject(with: JSONEncoder().encode(
            HOLStart(snapshot: "s", model: model, effort: nil, launch: launch, blueprint: blueprint))) as? [String: Any]
        let body = sent?["blueprint"] as? [String: Any]
        #expect(body?["kind"] as? String == "Fix" && body?["skills"] as? [String] == ["diagnosing_bugs"])
        #expect(body?["proposed_by"] == nil && body?["gaps"] == nil)  // the server rechecks the rest
        let shell = try JSONSerialization.jsonObject(with: JSONEncoder().encode(
            HOLStart(snapshot: "s", model: model, effort: nil, launch: nil, blueprint: blueprint))) as? [String: Any]
        #expect(shell?["blueprint"] == nil)
    }

    @Test func choiceOneIsTheGoalAndLaunchWaitsForAConfirmedBlueprint() {
        func choices(goal: String = "", kind: String? = nil, confirmed: Bool = false, running: Bool = false) -> HOLChoices {
            HOLChoices(HOLChoiceInput(workflow: "neo_session_protocol", workflows: 1, engine: "claude",
                                      engineLabel: "Claude Code", engineProblem: nil, source: nil, belief: "low",
                                      computer: "unavailable", computerApps: [], running: running,
                                      goal: goal, blueprintKind: kind, blueprintConfirmed: confirmed))
        }
        let empty = choices()
        #expect(empty.choice(.workflow).title == "Goal" && empty.choice(.workflow).value == "Not described")
        #expect(empty.choice(.workflow).status == .needed && empty.firstOpen == .workflow)
        #expect(empty.launchBlocker == "Make Choice 1: describe your goal and confirm the blueprint.")
        let proposed = choices(goal: "Fix the login test", kind: "Fix")
        #expect(proposed.choice(.workflow).value == "Fix: not confirmed" && proposed.launchBlocker != nil)
        let confirmed = choices(goal: "Fix the login test", kind: "Fix", confirmed: true)
        #expect(confirmed.choice(.workflow).status == .chosen && confirmed.choice(.workflow).value == "Fix: Fix the login test")
        #expect(confirmed.launchBlocker == nil)
        #expect(confirmed.summary[0] == "A Fix blueprint on Claude Code, with the crew.")
        #expect(confirmed.summary[1] == "Goal: Fix the login test")
        #expect(choices(goal: "Fix it", kind: "Fix", confirmed: true, running: true).choice(.workflow).status == .locked)
    }

    @Test func theStoreProposesConfirmsAndSendsTheBlueprint() async {
        let transport = HOLMutableTransport(nextOverview: holTestOverview())
        transport.proposal = NeoBlueprint(kind: "Fix", goal: "Fix the login test", tasks: ["Fix"], skills: ["diagnosing_bugs"],
                                          gaps: [NeoBlueprintGap(name: "graph_analysis", why: "map it")], proposedBy: "model")
        let store = HOLStore { transport }
        await store.refresh()
        #expect(store.availableSkills.map(\.name) == ["diagnosing_bugs", "unslop"])
        store.goal = "Fix the login test"
        #expect(await store.proposeBlueprint(stagedPath: "/vault/The_Interface_Many/Neo/Incoming/lib"))
        #expect(transport.proposals.first?.stagedPath == "/vault/The_Interface_Many/Neo/Incoming/lib")
        #expect(store.blueprint?.kind == "Fix" && !store.blueprintConfirmed)
        store.toggleSkill("unslop")
        store.confirmBlueprint()
        #expect(store.blueprintConfirmed && store.blueprint?.skills == ["diagnosing_bugs", "unslop"])
        store.setBlueprintKind("Review")  // so does any change to the blueprint
        #expect(!store.blueprintConfirmed && store.blueprint?.kind == "Review")
        store.setBlueprintKind("Fix")
        store.setBlueprintTasks("Reproduce\n\nFix\nProve")
        #expect(store.blueprint?.tasks == ["Reproduce", "Fix", "Prove"])
        store.toggleSkill("rm_rf")  // not an approved skill: never ticked
        #expect(store.blueprint?.skills == ["diagnosing_bugs", "unslop"])
        store.confirmBlueprint()
        store.goal = "Fix the login test properly"  // editing the goal un-confirms it
        #expect(!store.blueprintConfirmed)
        store.confirmBlueprint()
        #expect(store.blueprint?.goal == "Fix the login test properly")
        store.selectedEngine = "claude"
        _ = await store.start(store.overview!.sessions[0])
        #expect(transport.starts.last?.blueprint?.skills == ["diagnosing_bugs", "unslop"])
    }

    @Test func aWorkflowStarterFillsTheGoalAndTicksItsSkill() async {
        let transport = HOLMutableTransport(nextOverview: holTestOverview())
        let store = HOLStore { transport }
        await store.refresh()
        let starter = HOLSession(name: "unslop", purpose: "Review prose for AI-writing patterns.", runner: "aura_session_review",
                                 prompt: "Run unslop.")
        store.startFrom(starter)
        #expect(store.goal == "Review prose for AI-writing patterns." && store.selectedSession == "unslop")
        #expect(store.starterSkill == "unslop")
    }

    @Test func addingASkillAndReturningToAura() async {
        let transport = HOLMutableTransport(nextOverview: holTestOverview())
        let store = HOLStore { transport }
        await store.refresh()
        store.goal = "Fix it"
        store.blueprint = NeoBlueprint(kind: "Fix", goal: "Fix it", tasks: [], skills: ["diagnosing_bugs"])
        store.confirmBlueprint()
        store.selectedEngine = "claude"
        _ = await store.start(store.overview!.sessions[0])
        #expect(await store.addSkill("unslop"))
        #expect(transport.addedSkills == ["unslop"])
        await store.stopTerminal()  // Return to Aura: back to the neutral state
        #expect(store.goal.isEmpty && store.blueprint == nil && !store.blueprintConfirmed)
    }

    /// Code review (2026-12-04): a gap naming an installed but disabled skill goes to that skill,
    /// not to a New Skill draft its own name would refuse.
    @Test func aGapForAnInstalledSkillOpensThatSkill() throws {
        let installed = try JSONDecoder().decode(SkillInfo.self, from: Data("""
        {"name": "unslop", "status": "approved", "enabled": false, "version": "1.2.0", "purpose": "Tighten prose."}
        """.utf8))
        let workshop = WorkshopStore(skills: [installed])
        #expect(workshop.request(skill: "unslop", why: "tighten the prose") == .installed)
        #expect(workshop.draft == nil && workshop.requestedSkill == "unslop")
    }

    /// Code review (2026-12-04): a ChatView launch that fails leaves nothing confirmed in Choice 1.
    @Test func aFailedChatViewLaunchLeavesNothingConfirmed() async {
        let transport = HOLMutableTransport(nextOverview: holTestOverview("neo_session_protocol"))
        transport.startError = URLError(.cannotConnectToHost)
        let store = HOLStore { transport }
        await store.refresh()
        let card = NeoBlueprint(kind: "Fix", goal: "Fix it", tasks: [], skills: ["diagnosing_bugs"])
        _ = try? await store.launchForChatView(blueprint: card)
        #expect(!store.blueprintConfirmed && store.blueprint == nil)
    }

    @Test func aGapRequestOpensTheInboxSkillOrANewSkillDraft() {
        let workshop = WorkshopStore(inbox: [InboxItem(name: "graph_analysis", version: "1.0.0", purpose: "Map graphs.", error: nil)])
        #expect(workshop.request(skill: "graph_analysis", why: "map the graph") == .inbox)
        #expect(workshop.requestedSkill == "graph_analysis")
        #expect(workshop.request(skill: "schema_mapping", why: "map the schema") == .build)
        #expect(workshop.draft?.name == "schema_mapping")
        #expect(workshop.draft?.spec.contains("map the schema") == true)
        #expect(Specification.problems(workshop.draft!.spec).allSatisfy { !$0.contains("section") })
    }
}
