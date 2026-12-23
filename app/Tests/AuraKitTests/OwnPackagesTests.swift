import Foundation
import Testing
@testable import AuraKit

/// What the Workshop says about the packages Aura itself runs on (Aura's audit, 2026-12-23).
struct OwnPackagesTests {
    private static var decoder: JSONDecoder {
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        return decoder
    }

    @Test func theAuditsStateIsReadWithAndWithoutAurasOwnPackages() throws {
        let json = #"{"last_quick": "2026-12-23T19:15:12+00:00", "last_deep": null, "last_error": null, "running": false, "own": {"checked": 174, "at": "2026-12-23T19:15:12+00:00", "vulnerable": [{"name": "urllib3", "version": "1.26.4", "count": 7, "ids": ["GHSA-aaaa", "PYSEC-1"]}], "error": null}}"#
        let clock = try Self.decoder.decode(AuditClock.self, from: Data(json.utf8))
        #expect(clock.own?.checked == 174 && clock.own?.hasFindings == true)
        #expect(clock.own?.summary == "Aura's own packages: 174 checked, 1 has known vulnerabilities")
        #expect(clock.own?.vulnerable?.first?.line == "urllib3 1.26.4: 7 known (GHSA-aaaa, PYSEC-1, …)")
        let older = #"{"last_quick": null, "last_deep": null, "last_error": null, "running": false}"#
        #expect(try Self.decoder.decode(AuditClock.self, from: Data(older.utf8)).own == nil)  // an older server
        let none = #"{"last_quick": null, "last_deep": null, "last_error": null, "running": false, "own": null}"#
        #expect(try Self.decoder.decode(AuditClock.self, from: Data(none.utf8)).own == nil)
    }

    @Test func theLineSaysWhatWasFoundAndWhenALookCouldNotFinish() {
        #expect(OwnPackages(checked: 174, vulnerable: []).summary == "Aura's own packages: 174 checked, none has a known vulnerability")
        #expect(!OwnPackages(checked: 174, vulnerable: []).hasFindings)
        let two = [OwnPackages.Vulnerable(name: "a", version: "1", count: 1, ids: ["X-1"]),
                   OwnPackages.Vulnerable(name: "b", version: "2", count: 2, ids: ["X-2", "X-3"])]
        #expect(OwnPackages(checked: 174, vulnerable: two).summary == "Aura's own packages: 174 checked, 2 have known vulnerabilities")
        #expect(two[1].line == "b 2: 2 known (X-2, X-3)")
        #expect(OwnPackages(error: "ConnectError: offline").summary == "Aura's own packages: couldn't be checked yet")
        #expect(OwnPackages().summary == "Aura's own packages: not checked yet")
        #expect(OwnPackages(checked: 174, vulnerable: [], error: "ConnectError: offline").summary
                == "Aura's own packages: 174 checked, none has a known vulnerability (the last look couldn't finish; this is the one before)")
    }
}
