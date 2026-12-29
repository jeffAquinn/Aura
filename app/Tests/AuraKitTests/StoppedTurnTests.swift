import Foundation
import Testing
@testable import AuraKit

/// After a turn that was stopped, or whose stream couldn't be read whole, the chat panel shows what
/// the server says waits and not what the stream showed (tickets T1 and T2 of
/// mac-app-follow-ups-tickets.md, 2026-12-26; Aura's review of packet 10).
///
/// The server holds no card after a stopped turn, except a Developer's finished change. The panel
/// used to pass over a card's event while it was stopping and never ask, so a card could wait unseen;
/// and a card that was dropped under it stayed on screen until it was pressed.
@MainActor
struct StoppedTurnTests {
    private func store(_ transport: FakeTransport, items: [ChatStore.Item] = []) -> ChatStore {
        let s = ChatStore(items: items)
        s.transport = transport
        return s
    }

    private func eventually(_ condition: () -> Bool) async -> Bool {
        let deadline = ContinuousClock.now + .seconds(5)
        while ContinuousClock.now < deadline {
            if condition() { return true }
            try? await Task.sleep(for: .milliseconds(2))
        }
        return condition()
    }

    /// Long enough for an answer that was asked for to have come back and been applied.
    private func settled() async {
        for _ in 0..<200 { await Task.yield() }
        try? await Task.sleep(for: .milliseconds(20))
    }

    private func card(_ id: String, _ what: String = "delete file 'a.txt'") -> PendingAction {
        var action = PendingAction(tool: "delete_path", description: what)
        action.approvalID = id
        return action
    }

    private func holds(_ id: String?) -> ConversationInfo {
        ConversationInfo(messages: [], pending: id.map { PendingApproval(approvalId: $0, actions: [card($0)]) }, recoveryNote: nil)
    }

    /// The ids of the cards on screen that can still be answered.
    private func open(_ s: ChatStore) -> [String?] {
        s.items.filter { $0.role == .approval && $0.decisions == nil }.map { $0.actions.first?.approvalID }
    }

    @Test func aCardThatArrivedWhileStoppingIsShownWhenTheServerStillHoldsIt() async {
        let fake = FakeTransport(chat: [[.thinking, .text("partial")]])
        fake.hangChat = true
        fake.holdStop = true
        let s = store(fake)
        s.send("Apply the change")
        #expect(await eventually { s.phase == .streaming })
        s.stop()
        #expect(await eventually { fake.stoppedTurns.count == 1 })
        fake.say(.approval([card("a-1")]))  // it arrives while the panel is stopping, and is not shown
        fake.say(.done)
        fake.kept = holds("a-1")
        fake.finishChat()
        await s.turnTask?.value
        #expect(open(s).isEmpty && fake.askedWhatWaits == 0)  // the stop hasn't finished: nothing is asked yet
        fake.releaseStop()
        #expect(await eventually { s.phase == .awaitingApproval })
        #expect(open(s) == ["a-1"] && fake.askedWhatWaits == 1)
    }

    @Test func aCardTheServerDroppedWithItsStoppedTurnGoesFromTheScreen() async {
        let fake = FakeTransport(chat: [[.thinking, .approval([card("a-1")]), .stopped(partial: false), .done]])
        fake.kept = holds(nil)
        let s = store(fake)
        s.send("Delete a.txt")
        await s.turnTask?.value
        #expect(await eventually { open(s).isEmpty })
        #expect(s.phase == .idle && fake.askedWhatWaits == 1)
        #expect(s.items.contains { $0.role == .status && $0.text == "Stopped." })
        #expect(s.canSend)
    }

    @Test func theCardTheServerStillHoldsStaysAndIsNotShownTwice() async {
        let fake = FakeTransport(chat: [[.thinking, .approval([card("a-1")]), .stopped(partial: false), .done]])
        fake.kept = holds("a-1")
        let s = store(fake)
        s.send("Apply the change")
        await s.turnTask?.value
        #expect(await eventually { fake.askedWhatWaits == 1 })
        await settled()
        #expect(open(s) == ["a-1"] && s.phase == .awaitingApproval)
    }

    @Test func anotherCardOnScreenThatTheServerNoLongerHoldsGoesToo() async {
        let fake = FakeTransport(chat: [[.thinking, .approval([card("a-1")]), .stopped(partial: false), .done]])
        fake.kept = holds("a-2")  // the server holds another card than the one the stream showed
        let s = store(fake)
        s.send("Delete a.txt")
        await s.turnTask?.value
        #expect(await eventually { open(s) == ["a-2"] })
        #expect(s.phase == .awaitingApproval && fake.askedWhatWaits == 1)
    }

    @Test func aTurnThatWasNotStoppedIsTakenAtItsWord() async {
        let fake = FakeTransport(chat: [[.thinking, .approval([card("a-1")]), .done]])
        fake.kept = holds(nil)
        let s = store(fake)
        s.send("Delete a.txt")
        await s.turnTask?.value
        await settled()
        #expect(open(s) == ["a-1"] && s.phase == .awaitingApproval && fake.askedWhatWaits == 0)
    }

    @Test func whenTheServerCantBeAskedTheScreenStaysAsItWas() async {
        let fake = FakeTransport(chat: [[.thinking, .approval([card("a-1")]), .stopped(partial: false), .done]])
        let s = store(fake)  // `kept` is nil: the fake's server gives no answer
        s.send("Delete a.txt")
        await s.turnTask?.value
        #expect(await eventually { fake.askedWhatWaits == 1 })
        await settled()
        #expect(open(s) == ["a-1"] && s.phase == .awaitingApproval)
    }

    @Test func anAnswerThatComesBackAfterAnotherTurnBeganIsLetGo() async {
        let fake = FakeTransport(chat: [[.thinking, .stopped(partial: false), .done],
                                        [.thinking, .approval([card("a-2")]), .done]])
        fake.kept = holds(nil)
        fake.holdWhatWaits = true
        let s = store(fake)
        s.send("First")
        await s.turnTask?.value
        #expect(await eventually { fake.askedWhatWaits == 1 })  // asked, and the answer ("nothing waits") is on its way
        s.send("Second")
        await s.turnTask?.value
        #expect(open(s) == ["a-2"])
        fake.kept = holds("a-2")  // what the server holds by now
        fake.releaseWhatWaits()
        #expect(await eventually { fake.askedWhatWaits == 2 })  // the old answer is let go, and the question asked again
        #expect(open(s) == ["a-2"])  // the old answer took nothing away
        fake.releaseWhatWaits()
        await settled()
        #expect(open(s) == ["a-2"] && s.phase == .awaitingApproval && fake.askedWhatWaits == 2)
    }

    @Test func aDevelopersOwnCardIsNeverTakenAwayByThis() async {
        var changes = ChatStore.Item(role: .approval, text: "", actions: [PendingAction(tool: "apply_change", description: "edit a.py")])
        changes.fromDeveloper = true
        let fake = FakeTransport(chat: [[.thinking, .stopped(partial: false), .done]])
        fake.kept = holds(nil)
        let s = store(fake, items: [changes])
        s.send("Never mind")
        await s.turnTask?.value
        #expect(await eventually { fake.askedWhatWaits == 1 })
        await settled()
        #expect(s.items.contains { $0.fromDeveloper && $0.decisions == nil })
    }

    @Test func aStoppedSlackTurnsCardGoesToo() async {
        let fake = FakeTransport()
        fake.kept = holds(nil)
        let s = store(fake)
        func frame(_ kind: String, _ seq: Int, _ event: AuraEvent? = nil, card: String? = nil) -> MirrorFrame {
            MirrorFrame(kind: kind, seq: seq, turnID: "r", origin: "slack", said: nil, place: nil, event: event, approvalID: card)
        }
        s.applyMirror(frame("turn", 1))
        s.applyMirror(frame("approval", 2, .approval([card("a-9")]), card: "a-9"))
        #expect(open(s) == ["a-9"])
        s.applyMirror(frame("stopped", 3, .stopped(partial: false)))
        s.applyMirror(frame("done", 4))
        #expect(await eventually { open(s).isEmpty })
        #expect(s.phase == .idle && fake.askedWhatWaits == 1)
    }

    /// A Slack turn stopped from the Mac: the server may still hold a card for it (a Developer's
    /// finished change), and the feed need not say `stopped` for the panel to ask.
    @Test func aSlackTurnStoppedFromTheMacAsksWhatWaitsToo() async {
        let fake = FakeTransport()
        let s = store(fake)
        s.applyMirror(MirrorFrame(kind: "turn", seq: 1, turnID: "r", origin: "slack", said: "Fix it", place: nil, event: nil, approvalID: nil))
        s.stop()
        #expect(await eventually { fake.stoppedTurns == ["r"] })
        await settled()
        #expect(fake.askedWhatWaits == 0)  // its turn is still open: the feed's `done` ends it
        fake.kept = holds("a-5")
        s.applyMirror(MirrorFrame(kind: "done", seq: 2, turnID: "r", origin: "slack", said: nil, place: nil, event: nil, approvalID: nil))
        #expect(await eventually { open(s) == ["a-5"] })
        #expect(s.phase == .awaitingApproval && fake.askedWhatWaits == 1)
    }

    /// A card that carries no id can't be told from the one that waits, so it is left as it is.
    @Test func aCardWithNoIdIsLeftAlone() async {
        let unnamed = PendingAction(tool: "delete_path", description: "delete file 'a.txt'")
        let fake = FakeTransport(chat: [[.thinking, .approval([unnamed]), .stopped(partial: false), .done]])
        fake.kept = holds(nil)
        let s = store(fake)
        s.send("Delete a.txt")
        await s.turnTask?.value
        #expect(await eventually { fake.askedWhatWaits == 1 })
        await settled()
        #expect(open(s) == [nil] && s.phase == .awaitingApproval)
        // And when the server holds a card: that one is shown beside it.
        let other = FakeTransport(chat: [[.thinking, .approval([unnamed]), .stopped(partial: false), .done]])
        other.kept = holds("a-2")
        let t = store(other)
        t.send("Delete a.txt")
        await t.turnTask?.value
        #expect(await eventually { open(t) == [nil, "a-2"] })
    }

    /// The answer is about the conversation that was on screen when it was asked for. Once that has
    /// moved on, by any way, the answer is let go.
    @Test func anAnswerThatComesBackAfterTheConversationMovedOnIsLetGo() async {
        func asked() async -> (FakeTransport, ChatStore) {
            let fake = FakeTransport(chat: [[.thinking, .stopped(partial: false), .done]])
            fake.kept = holds("a-1")  // what the answer will say
            fake.holdWhatWaits = true
            let s = store(fake)
            s.send("First")
            await s.turnTask?.value
            #expect(await eventually { fake.askedWhatWaits == 1 })
            return (fake, s)
        }
        // A new chat. The question is asked again, of the conversation as it is now.
        var (fake, s) = await asked()
        await s.newConversation()
        fake.kept = holds(nil)
        fake.holdWhatWaits = false
        fake.releaseWhatWaits()
        #expect(await eventually { fake.askedWhatWaits == 2 })
        await settled()
        #expect(open(s).isEmpty && s.phase == .idle)
        // The conversation shown again as the server has it, where nothing waits by then.
        (fake, s) = await asked()
        fake.kept = holds(nil)
        await s.reloadConversation()
        fake.holdWhatWaits = false
        fake.releaseWhatWaits()
        #expect(await eventually { fake.askedWhatWaits == 2 })
        await settled()
        #expect(open(s).isEmpty && s.phase == .idle)
        // The server gone.
        (fake, s) = await asked()
        s.connectionLost("Aura stopped.")
        fake.releaseWhatWaits()
        await settled()
        #expect(!s.items.contains { $0.role == .approval } && fake.askedWhatWaits == 1)  // there is no server to ask again
        // A Slack turn, with its own card.
        (fake, s) = await asked()
        func frame(_ kind: String, _ seq: Int, _ event: AuraEvent? = nil, card: String? = nil) -> MirrorFrame {
            MirrorFrame(kind: kind, seq: seq, turnID: "r", origin: "slack", said: nil, place: nil, event: event, approvalID: card)
        }
        s.applyMirror(frame("turn", 1))
        s.applyMirror(frame("approval", 2, .approval([card("a-7")]), card: "a-7"))
        s.applyMirror(frame("done", 3))
        fake.kept = holds("a-7")
        fake.holdWhatWaits = false
        fake.releaseWhatWaits()
        #expect(await eventually { fake.askedWhatWaits == 2 })
        await settled()
        #expect(open(s) == ["a-7"] && s.phase == .awaitingApproval)
    }

    /// A card the server still holds after a stop (a Developer's finished change) is never left off
    /// screen: every message would be refused for want of its answer, with nothing to answer.
    @Test func aKeptCardIsShownEvenWhenTheFirstAnswerWasLetGoOrNeverCame() async {
        let refusal = AuraClientError.http(status: 409, message: "Aura is waiting for your answer to an approval request.")
        // The answer was let go, because the person sent a message while it was on its way.
        var fake = FakeTransport(chat: [[.thinking, .stopped(partial: false), .done], [.thinking]])
        fake.kept = holds("a-1")
        fake.holdWhatWaits = true
        var s = store(fake)
        s.send("First")
        await s.turnTask?.value
        #expect(await eventually { fake.askedWhatWaits == 1 })
        fake.failChat = URLError(.networkConnectionLost)  // a turn that fails without the server's word: it asks nothing by itself
        s.send("Second")
        await s.turnTask?.value
        #expect(open(s).isEmpty && fake.askedWhatWaits == 1)
        fake.holdWhatWaits = false
        fake.releaseWhatWaits()
        #expect(await eventually { open(s) == ["a-1"] })
        #expect(s.phase == .awaitingApproval && fake.askedWhatWaits == 2)
        // The server couldn't be asked the first time: it is asked again when the next turn ends.
        fake = FakeTransport(chat: [[.thinking, .stopped(partial: false), .done], [.thinking]])
        s = store(fake)
        s.send("First")
        await s.turnTask?.value
        #expect(await eventually { fake.askedWhatWaits == 1 })
        await settled()
        #expect(open(s).isEmpty)
        fake.kept = holds("a-1")
        fake.failChat = refusal
        s.send("Second")
        await s.turnTask?.value
        #expect(await eventually { open(s) == ["a-1"] })
        #expect(s.phase == .awaitingApproval && fake.askedWhatWaits == 2)
    }

    /// A message refused because a card waits that this panel doesn't show: the panel asks, and shows it.
    /// No stop came before it, and no earlier question that failed (Aura's review of packet 11).
    @Test func aMessageRefusedBecauseACardWaitsBringsThatCardOnScreen() async {
        let fake = FakeTransport(chat: [[.thinking]])
        fake.failChat = AuraClientError.http(status: 409, message: "Aura is waiting for your answer to an approval request.")
        fake.kept = holds("a-1")
        let s = store(fake)
        s.send("Hi")
        await s.turnTask?.value
        #expect(await eventually { open(s) == ["a-1"] })
        #expect(s.phase == .awaitingApproval && fake.askedWhatWaits == 1 && s.items.contains { $0.role == .error })
        // A refusal that is no 409 asks nothing.
        let other = FakeTransport(chat: [[.thinking]])
        other.failChat = AuraClientError.http(status: 422, message: "This message is too large for the model.")
        other.kept = holds("a-1")
        let t = store(other)
        t.send("Hi")
        await t.turnTask?.value
        await settled()
        #expect(open(t).isEmpty && other.askedWhatWaits == 0)
    }

    /// An answer names the card that was pressed and no other, whichever card waits (the rule the
    /// Windows store keeps too; Aura's review of packet 11). The server refuses an id that isn't the
    /// card that waits, so a press on a card that has gone never answers the next one.
    @Test func anAnswerNamesTheCardThatWasPressedAndNoOther() async {
        let fake = FakeTransport(chat: [[.thinking, .approval([card("a-1")]), .done]], approve: [[.thinking, .done], [.thinking, .done]])
        let s = store(fake)
        s.send("Delete a.txt")
        await s.turnTask?.value
        let first = s.items.first { $0.role == .approval }!.id
        // A second card comes on screen from a Slack turn; the first is still drawn above it.
        func frame(_ kind: String, _ seq: Int, _ event: AuraEvent? = nil, card: String? = nil) -> MirrorFrame {
            MirrorFrame(kind: kind, seq: seq, turnID: "r", origin: "slack", said: nil, place: nil, event: event, approvalID: card)
        }
        s.applyMirror(frame("turn", 1))
        s.applyMirror(frame("approval", 2, .approval([card("a-2")]), card: "a-2"))
        s.applyMirror(frame("done", 3))
        #expect(open(s) == ["a-1", "a-2"])
        s.decide([true], on: first)
        await s.turnTask?.value
        #expect(fake.answeredCards == ["a-1"])  // the one pressed, though the other is the newer
        let second = s.items.last { $0.role == .approval && $0.decisions == nil }!.id
        s.decide([false], on: second)
        await s.turnTask?.value
        #expect(fake.answeredCards == ["a-1", "a-2"])
    }

    /// What the server says after `stopped` is shown, though the panel is still stopping: it is how the
    /// person learns that finished work was dropped, and why (Aura's ruling on packet 12).
    @Test func whatTheServerSaysAfterAStopIsShownWhileThePanelIsStillStopping() async {
        let fake = FakeTransport(chat: [[.thinking, .text("partial")]])
        fake.hangChat = true
        fake.holdStop = true
        fake.kept = holds(nil)
        let s = store(fake)
        s.send("Have Claude Code file my notes.")
        #expect(await eventually { s.phase == .streaming })
        s.stop()
        #expect(await eventually { fake.stoppedTurns.count == 1 })
        fake.say(.text(" and more the model was saying"))  // before `stopped`: not shown
        fake.say(.stopped(partial: true))
        fake.say(.text("The changes were too large to show, so the working copy was dropped."))
        fake.say(.done)
        fake.finishChat()
        await s.turnTask?.value
        fake.releaseStop()
        #expect(await eventually { s.phase == .idle })
        let said = s.items.filter { $0.role == .aura }.map(\.text).joined(separator: "|")
        #expect(said.contains("The changes were too large to show") && !said.contains("and more the model was saying"))
    }

    /// What the server says after `stopped` is a reply of its own, below "Stopped." (contract/v1/chat-stopped-said):
    /// it is never joined to the reply the stop cut short, also when that reply's last words were still
    /// waiting to be drawn when the stop came (packet 28).
    @Test func whatAStoppedTurnDroppedIsNeverJoinedToTheReplyTheStopCutShort() async {
        let dropped = "The changes were too large to show, so the working copy was dropped."
        let fake = FakeTransport(chat: [[.thinking, .text("Tides"), .text(" follow"), .stopped(partial: true), .text(dropped), .done]])
        fake.kept = holds(nil)
        let s = store(fake)
        s.send("Have Claude Code file my notes.")
        await s.turnTask?.value
        #expect(await eventually { s.phase == .idle })
        let shown = s.items.filter { $0.role == .aura || $0.role == .status }.map(\.text)
        #expect(shown.suffix(3) == ["Tides follow", "Stopped. Whatever Aura had already done stays done.", dropped])
    }

    /// T2: a stream that couldn't be read whole is not taken at its word either.
    @Test func aStreamThatCouldntBeReadWholeSaysSoAndAsksWhatWaits() async {
        let fake = FakeTransport(chat: [[.thinking, .approval([card("made-up")]), .done]])
        fake.failChat = AuraClientError.unreadableStream
        fake.kept = holds(nil)
        let s = store(fake)
        s.send("Read that page")
        await s.turnTask?.value
        #expect(await eventually { open(s).isEmpty })
        #expect(fake.askedWhatWaits == 1 && s.phase == .idle)
        #expect(s.items.last { $0.role == .error }?.text == AuraClientError.unreadableWords)
    }

    /// T2: a frame of the mirror feed that couldn't be read is not passed over in silence.
    @Test func aMirrorFrameThatCouldntBeReadAsksWhatWaits() async {
        let fake = FakeTransport()
        fake.kept = holds("a-3")
        let s = store(fake)
        s.applyMirror(MirrorFrame(kind: "ready", seq: 7, turnID: nil, origin: nil, said: nil, place: nil, event: nil, approvalID: nil))
        s.applyMirror(MirrorFrame(kind: MirrorFrame.unreadable, seq: 7, turnID: nil, origin: nil, said: nil, place: nil, event: nil, approvalID: nil))
        #expect(await eventually { open(s) == ["a-3"] })
        #expect(s.mirrorSeq == 7 && s.phase == .awaitingApproval && fake.askedWhatWaits == 1)
    }
}
