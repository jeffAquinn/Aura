import Foundation
import AuraKit
import Testing
@testable import AuraUI

@Test func chatSkillQueryPreservesPathsAndArguments() {
    #expect(ChatSkillCommand.query("/") == "")
    #expect(ChatSkillCommand.query("/Resolve-C") == "resolve_c")
    #expect(ChatSkillCommand.query("/resolve_why ") == nil)
    #expect(ChatSkillCommand.query("/Users/me/a.pdf") == nil)
    #expect(ChatSkillCommand.query("look /here") == nil)
}

@Test func planIsOfferedWhileItsNameIsTyped() {
    #expect(ChatSkillCommand.offersPlan("") && ChatSkillCommand.offersPlan("pl") && ChatSkillCommand.offersPlan("plan"))
    #expect(!ChatSkillCommand.offersPlan("planner") && !ChatSkillCommand.offersPlan("resolve"))
    #expect(ChatSkillCommand.query(ChatSkillCommand.plan) == nil)  // chosen: the list closes
}

@Test func chatSkillMatchesOnlyLoadedWorkshopTools() throws {
    let skills = try JSONDecoder().decode([SkillInfo].self, from: Data("""
    [
      {"name":"resolve_why","enabled":true,"loaded":true,"status":"approved","purpose":"Intent","version":"1"},
      {"name":"neo_session_protocol","enabled":true,"loaded":true,"status":"approved","purpose":"Session","version":"1"},
      {"name":"other","enabled":false,"loaded":false,"status":"approved","purpose":"Intent","version":"1"},
      {"name":"triage","enabled":true,"loaded":true,"status":"approved","purpose":"Resolve issues","version":"1"}
    ]
    """.utf8))
    #expect(ChatSkillCommand.matches(skills, query: "resolve").map(\.name) == ["resolve_why", "triage"])
    #expect(ChatSkillCommand.matches(skills, query: "").count == 2)
}
