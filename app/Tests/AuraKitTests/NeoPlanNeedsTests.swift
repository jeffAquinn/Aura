import Foundation
import Testing
@testable import AuraKit

/// N3: the plan card shows every package a plan needs, with its warnings, and Approve sends back the
/// fingerprint of exactly what it showed.
@MainActor
struct NeoPlanNeedsTests {
    static let ack = String(repeating: "c", count: 64)
    static let two = """
    {"state": "ready", "ack": "\(ack)", "present": ["numpy==2.4.6"], "packages": [
      {"name": "lxml", "version": "6.0.2", "direct": true, "file": "f", "sha256": "abcdef0123456789", "licence": "BSD-3-Clause", "risk": "yellow",
       "findings": [{"check": "modules", "severity": "yellow", "message": "holds compiled code, which can't be read here", "detail": "lxml/etree.so",
                     "why": "Nobody can read what compiled code does.", "fix": "Prefer another."},
                    {"check": "modules", "severity": "info", "message": "imported as lxml", "detail": "f", "why": "", "fix": ""},
                    {"check": "provenance", "severity": "pass", "message": "known", "detail": "", "why": "", "fix": ""}]},
      {"name": "helper", "version": "1.0", "direct": false, "file": "g", "sha256": "ff00", "licence": "MIT", "risk": "green", "findings": []}]}
    """

    static func plan(_ needs: String) throws -> NeoPlanState {
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        return try #require(try decoder.decode(HOLPlanAnswer.self, from: Data("""
        {"plan": {"state": "proposed", "digest": "\(String(repeating: "a", count: 64))", "problem": "",
          "tickets": [{"number": 0, "title": "t", "scope": [], "check": "true", "size": "small", "stages": "", "skills": [],
                       "handoff": "Goal: t"}],
          "goal_check": "true", "expected_failure": "No such file", "needs": \(needs), "limits": {"turns": 0, "minutes": 0}}}
        """.utf8)).plan)
    }

    @Test func everyPackageIsListedWithWhatTheApprovalCovers() throws {
        let needs = try #require(try Self.plan(Self.two).needs)
        let packages = needs.toAdd
        #expect(packages.map(\.title) == ["lxml 6.0.2", "helper 1.0"])
        #expect(packages[0].facts == "the plan asks for it · licence BSD-3-Clause · sha256 abcdef012345")
        #expect(packages[1].facts == "another package pulls it in · licence MIT · sha256 ff00")
        #expect(packages[0].warnings.map(\.message) == ["holds compiled code, which can't be read here"] && packages[1].warnings.isEmpty)
        #expect(packages[0].notes.map(\.message) == ["imported as lxml"])  // a pass says nothing the user must read
        #expect(needs.heading == "This plan adds 2 packages to Create's container")
        #expect(needs.warning?.contains("lxml") == true && needs.warning?.contains("helper") == false)
        #expect(needs.warning?.contains("Approve") == true)  // said: approving accepts them
    }

    @Test func aPackageThatIsntGreenIsNeverShownWithoutAWarning() throws {
        let odd = Self.two.replacingOccurrences(of: #""risk": "green""#, with: #""risk": "yellow""#)
        #expect(try #require(try Self.plan(odd).needs).warning?.contains("helper") == true)
        let older = #"{"state": "ready", "ack": "\#(Self.ack)", "packages": [{"name": "x", "version": "1"}], "present": []}"#
        let needs = try #require(try Self.plan(older).needs)
        #expect(needs.warning?.contains("x") == true && needs.toAdd[0].facts.contains("licence not stated"))
    }

    @Test func approveNeedsTheFingerprintOfWhatTheCardShows() throws {
        #expect(try Self.plan(Self.two).canApprove)
        let without = try Self.plan(Self.two.replacingOccurrences(of: Self.ack, with: ""))
        #expect(!without.canApprove && without.canDeny)
        #expect(try Self.plan(#"{"state": "ready", "packages": [], "present": ["numpy==2.4.6"]}"#).canApprove)  // nothing is added
        #expect(try Self.plan("{}").canApprove)
    }

    @Test func approvingSendsTheFingerprintAndRefusesACardThatChanged() async throws {
        let transport = HOLMutableTransport(nextOverview: holTestOverview())
        let store = HOLStore { transport }
        await store.refresh()
        await store.start(holTestOverview().sessions[0])
        let plan = try Self.plan(Self.two)
        var neo = NeoOrchestrationState(dispatchPolicy: "sequential", humanApprovalRequired: true, mandate: "safe",
                                        budget: nil, threads: nil, agents: [], tasks: [], events: [])
        neo.plan = plan
        transport.nextNeo = neo
        await store.sendMessage("plan it")
        let blind = await store.decidePlan(approve: true)  // nothing says which card was read
        #expect(!blind && transport.planAnswers.isEmpty && store.planError?.contains("changed") == true)
        let stale = await store.decidePlan(approve: true, shown: try Self.plan(Self.two.replacingOccurrences(of: "BSD-3-Clause", with: "MIT")))
        #expect(!stale && transport.planAnswers.isEmpty)
        let approved = await store.decidePlan(approve: true, shown: plan)
        #expect(approved && transport.planAnswers == ["true \(Self.ack)"])
    }

    @Test func denyNeverWaitsForThePackages() async throws {
        let transport = HOLMutableTransport(nextOverview: holTestOverview())
        let store = HOLStore { transport }
        await store.refresh()
        await store.start(holTestOverview().sessions[0])
        var neo = NeoOrchestrationState(dispatchPolicy: "sequential", humanApprovalRequired: true, mandate: "safe",
                                        budget: nil, threads: nil, agents: [], tasks: [], events: [])
        neo.plan = try Self.plan(Self.two)
        transport.nextNeo = neo
        await store.sendMessage("plan it")
        let denied = await store.decidePlan(approve: false)
        #expect(denied && transport.planAnswers == ["false "])
    }
}
