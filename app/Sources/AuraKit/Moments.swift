import Foundation

public struct MomentOptions: Codable, Equatable, Sendable {
    public var recognition = false
    public var personalized = false
    public var acoustic = false
    public var permanent = false
    public init() {}

    public init(from decoder: Decoder) throws {
        let values = try decoder.container(keyedBy: CodingKeys.self)
        recognition = try values.decode(Bool.self, forKey: .recognition)
        personalized = try values.decode(Bool.self, forKey: .personalized)
        acoustic = try values.decode(Bool.self, forKey: .acoustic)
        permanent = try values.decodeIfPresent(Bool.self, forKey: .permanent) ?? false
    }
}

public struct MomentDecision: Encodable, Sendable {
    public let action: String
    let options: MomentOptions?
    let id: String?
    let revision: Int?
    let kind: String?
    let before: String?
    let change: String?

    public init(_ action: String, item: MomentItem? = nil, options: MomentOptions? = nil,
                kind: String? = nil, before: String? = nil, change: String? = nil) {
        self.action = action
        self.id = item?.id
        self.revision = item?.revision
        self.options = options
        self.kind = kind
        self.before = before
        self.change = change
    }
}

public struct MomentItem: Identifiable, Decodable, Sendable {
    public let id, kind, source, previousState, proposedChange, validation, observedAt: String
    public let revision: Int
    public let evidenceRefs: [String]
}

public struct MomentReview: Decodable, Sendable {
    public let options: MomentOptions
    public let pending, saved: [MomentItem]
    public let libraryUnavailable: Bool?
}

public struct TurnExpression: Encodable, Sendable {
    let mode: String
    let delivery: ProsodyFeatures?
    public init(mode: String, delivery: ProsodyFeatures? = nil) {
        self.mode = mode
        self.delivery = mode == "dictated" ? delivery : nil
    }
}
