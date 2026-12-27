import CryptoKit
import Foundation
import Testing

/// Test-only synthetic examples. No live approval types or client calls.
struct CreationFactsTests {
    private struct Vector: Decodable {
        let name, scope, request_id, input, expected: String
        let canonical, digest: String?
        let decision: Decision

        struct Decision: Decodable {
            let request_id, digest: String
            let consent: String?
            let understood: Bool?
            let exactFields: Bool

            struct Key: CodingKey {
                let stringValue: String
                var intValue: Int? { nil }
                init?(stringValue: String) { self.stringValue = stringValue }
                init?(intValue: Int) { return nil }
            }

            enum CodingKeys: String, CodingKey { case request_id, digest, consent, understood }

            init(from decoder: Decoder) throws {
                let keys = try decoder.container(keyedBy: Key.self).allKeys.map(\.stringValue)
                exactFields = Set(keys) == ["request_id", "digest", "consent", "understood"]
                let fields = try decoder.container(keyedBy: CodingKeys.self)
                request_id = try fields.decode(String.self, forKey: .request_id)
                digest = try fields.decode(String.self, forKey: .digest)
                consent = try fields.decodeIfPresent(String.self, forKey: .consent)
                understood = try? fields.decode(Bool.self, forKey: .understood)
            }
        }
    }

    private func text(_ value: String) -> Bool {
        !value.trimmingCharacters(in: .whitespaces).isEmpty &&
        value.utf8.allSatisfy { (32...126).contains($0) && $0 != 34 && $0 != 92 }
    }

    private func integer(_ value: Any?) -> Int? {
        guard let n = value as? NSNumber, CFGetTypeID(n) != CFBooleanGetTypeID() else { return nil }
        return n as? Int
    }

    private func canonical(_ raw: String) throws -> String? {
        let data = Data(raw.utf8)
        let strings = ["function", "data", "destination", "recovery"]
        guard let fields = try JSONSerialization.jsonObject(with: data) as? [String: Any],
              fields.count == 7, integer(fields["version"]) == 1,
              fields["currency"] as? String == "USD",
              let cost = integer(fields["cost_cents"]), (0..<(1 << 53)).contains(cost),
              strings.allSatisfy({ text(fields[$0] as? String ?? "") }) else { return nil }
        // Reconstruct the bytes. A duplicate key cannot survive the round trip.
        let bytes = try JSONSerialization.data(withJSONObject: fields, options: [.sortedKeys, .withoutEscapingSlashes])
        return bytes == data ? raw : nil
    }

    @Test func syntheticVectorsMatch() throws {
        let url = ContractTests.folder.deletingLastPathComponent().appendingPathComponent("creation/vectors.json")
        let vectors = try JSONDecoder().decode([Vector].self, from: Data(contentsOf: url))
        #expect(vectors.count == 22)
        for v in vectors {
            let encoded = try canonical(v.input)
            #expect(encoded == v.canonical, "\(v.name)")
            let digest = encoded.map { value in
                SHA256.hash(data: Data(("aura.synthetic.v1\n" + value).utf8))
                    .map { String(format: "%02x", $0) }.joined()
            }
            #expect(digest == v.digest, "\(v.name)")
            let d = v.decision
            let allow = v.scope == "synthetic" && digest != nil && text(v.request_id) &&
                d.exactFields && d.request_id == v.request_id && d.digest == digest &&
                d.understood == true && d.consent == "allow once"
            #expect((allow ? "would grant" : "refuse") == v.expected, "\(v.name)")
        }
    }
}
