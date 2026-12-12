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

    // ── R11 T2 (skills-audit-plan.md, Amendment 1): suggested needs on the card and in the HOL Terminal ──

    static let withNeeds = Data("""
    {"kind": "Research & Design", "goal": "Write the plan", "tasks": ["Read"], "skills": ["wayfinder"],
     "gaps": [{"name": "release_notes", "why": "not approved and enabled"}], "proposed_by": "model",
     "id": "0a1b2c3d4e5f",
     "needs": [{"name": "plan_writing", "why": "Write a plan that breaks the work into tickets",
                "match": "to_tickets", "count": 2},
               {"name": "architect_review_verification", "why": "named as a skill, but no such skill exists",
                "match": "", "count": 0}]}
    """.utf8)

    @Test func suggestedNeedsDecodeApartFromGapsAndAnOlderReplyHasNone() throws {
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        let blueprint = try decoder.decode(NeoBlueprint.self, from: Self.withNeeds)
        #expect(blueprint.id == "0a1b2c3d4e5f" && blueprint.gaps.map(\.name) == ["release_notes"])
        #expect(blueprint.needs.map(\.name) == ["plan_writing", "architect_review_verification"])
        let plan = blueprint.needs[0]
        #expect(plan.summary == "plan_writing: Write a plan that breaks the work into tickets. "
                + "Closest skill: to_tickets. Suggested 2 times before.")
        #expect(blueprint.needs[1].summary == "architect_review_verification: named as a skill, but no such skill "
                + "exists. No close skill. Not suggested before.")
        let older = try decoder.decode(NeoBlueprint.self, from: Self.proposal)
        #expect(older.needs.isEmpty && older.id == "")
        // Aura's round-2 HOLD: the card shows each need's reason, closest skill and exact-name count too.
        #expect(blueprint.suggestedNeedsLine == "Suggested needs (no skill has them): plan_writing: Write a plan "
                + "that breaks the work into tickets. Closest skill: to_tickets. Suggested 2 times before. "
                + "architect_review_verification: named as a skill, but no such skill exists. No close skill. "
                + "Not suggested before. Request one in the HOL Terminal.")
        #expect(older.suggestedNeedsLine == nil)  // the card shows nothing when there are none
    }

    @Test func theStartRequestSendsTheNeedsAndTheProposalIdBack() throws {
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        let blueprint = try decoder.decode(NeoBlueprint.self, from: Self.withNeeds)
        let launch = try NeoSessionLaunch(engine: "claude", decision: .launched)
        let model = ModelChoice(provider: "ollama", model: "qwen")
        let sent = try JSONSerialization.jsonObject(with: JSONEncoder().encode(
            HOLStart(snapshot: "s", model: model, effort: nil, launch: launch, blueprint: blueprint))) as? [String: Any]
        let body = try #require(sent?["blueprint"] as? [String: Any])
        #expect(body["id"] as? String == "0a1b2c3d4e5f")
        let needs = try #require(body["needs"] as? [[String: Any]])
        let names: [String] = needs.compactMap { $0["name"] as? String }
        #expect(names == ["plan_writing", "architect_review_verification"])
        let first = try #require(needs.first)
        #expect(first["why"] as? String == "Write a plan that breaks the work into tickets")
        #expect(first["match"] as? String == "to_tickets")
        #expect(first["count"] == nil)  // the count is the server's, never sent back
    }

    @Test func aNeedOffersRequestAlwaysAndAddToSessionOnlyWhenEligible() {
        let need = NeoBlueprintNeed(name: "plan_writing", why: "Write the plan", match: "to_tickets", count: 1)
        let request = NeoBlueprintNeed.Action.request(name: "plan_writing",
                                                      why: "meet a need Aura's blueprint named: write the plan")
        // Before launch (no running session): Request only, through D8 with the reason prefilled.
        #expect(need.actions(approved: ["to_tickets"], sessionSkills: nil) == [request])
        // Running, the closest skill approved and enabled and not in the session: Add to session too.
        #expect(need.actions(approved: ["to_tickets"], sessionSkills: ["wayfinder"])
                == [request, .addToSession("to_tickets")])
        #expect(need.actions(approved: ["to_tickets"], sessionSkills: ["to_tickets"]) == [request])  // already in
        #expect(need.actions(approved: [], sessionSkills: ["wayfinder"]) == [request])  // not approved and enabled
        let none = NeoBlueprintNeed(name: "x_y", why: "why", match: "", count: 0)
        #expect(none.actions(approved: ["to_tickets"], sessionSkills: [])
                == [.request(name: "x_y", why: "meet a need Aura's blueprint named: why")])
    }

    /// Code review of T2: Request reaches the Workshop's "A skill that can …" goal, so a need's reason
    /// must read as a capability there, and the server's placeholder reason must not be pasted in.
    @Test func aNeedsRequestReadsAsAWorkshopGoal() {
        let workshop = WorkshopStore { HOLMutableTransport(nextOverview: holTestOverview()) }
        let plan = NeoBlueprintNeed(name: "plan_writing", why: "Write a plan that breaks the work into tickets.")
        guard case let .request(name, why) = plan.actions(approved: [], sessionSkills: nil)[0] else {
            Issue.record("no Request"); return
        }
        workshop.request(skill: name, why: why)
        #expect(workshop.draft?.spec.contains("A skill that can meet a need Aura's blueprint named: write a plan "
                                              + "that breaks the work into tickets, requested") == true)
        let unnamed = NeoBlueprintNeed(name: "architect_review_verification",
                                       why: "named as a skill, but no such skill exists")
        guard case let .request(_, placeholder) = unnamed.actions(approved: [], sessionSkills: nil)[0] else {
            Issue.record("no Request"); return
        }
        #expect(placeholder == "do what its name, architect_review_verification, describes")
    }

    /// Aura's R11 review, round 2: a proposal refused because the skill registry can't be read says so in
    /// the app (server.py REGISTRY_UNREADABLE, sent as a 409), never the generic "ran into a problem".
    @Test func anUnreadableRegistryIsShownAsTheServerWroteIt() {
        let reason = "The skill registry couldn't be read, so Aura can't say which skills are approved. "
            + "Check the Workshop, then try again."
        #expect(FriendlyMessage.describe(AuraClientError.http(status: 409, message: reason)) == reason)
    }
}
