using System.Net;
using System.Net.Sockets;
using System.Text;
using System.Text.Json.Nodes;
using Aura.Client;
using Aura.Core;

namespace Aura.Core.Tests;

/// <summary>A stand-in for the network: it answers each request as a test says, and keeps what was
/// sent, as it was sent.</summary>
public sealed class Network(Func<HttpRequestMessage, CancellationToken, Task<HttpResponseMessage>> answer) : HttpMessageHandler
{
    public sealed record Sent(string Method, Uri Address, IReadOnlyDictionary<string, string> Headers, string? Body);

    public List<Sent> Seen { get; } = [];

    protected override async Task<HttpResponseMessage> SendAsync(HttpRequestMessage request, CancellationToken cancel)
    {
        var headers = request.Headers.Concat(request.Content?.Headers.AsEnumerable() ?? []).ToDictionary(pair => pair.Key, pair => string.Join(",", pair.Value));
        var body = request.Content is null ? null : await request.Content.ReadAsStringAsync(cancel);
        lock (Seen)
        {
            Seen.Add(new Sent(request.Method.Method, request.RequestUri!, headers, body));
        }
        return await answer(request, cancel);
    }

    public static Network Says(int status, string body, string type = "application/json") => new((_, _) => Task.FromResult(Said(status, Encoding.UTF8.GetBytes(body), type)));

    public static HttpResponseMessage Said(int status, byte[] body, string type) => Said(status, new MemoryStream(body), type);

    public static HttpResponseMessage Said(int status, Stream body, string type)
    {
        var response = new HttpResponseMessage((HttpStatusCode)status) { Content = new StreamContent(body) };
        response.Content.Headers.TryAddWithoutValidation("Content-Type", type);
        return response;
    }
}

/// <summary>A body that comes as a test says: these pieces in order, each handed over whole, and
/// then what the last step says: the end, a break, or nothing more for ever.</summary>
public sealed class Pieces(IEnumerable<byte[]> pieces, Pieces.Then then = Pieces.Then.Ends, TimeSpan? between = null) : Stream
{
    public enum Then { Ends, Breaks, Hangs }

    private Queue<byte[]> left = new(pieces.Where(piece => piece.Length > 0));
    public int Given { get; private set; }
    public bool Closed { get; private set; }

    public override async ValueTask<int> ReadAsync(Memory<byte> buffer, CancellationToken cancel = default)
    {
        cancel.ThrowIfCancellationRequested();  // as a connection's own stream does: a read that was cancelled reads nothing
        if (left.Count == 0)
        {
            switch (then)
            {
                case Then.Breaks: throw new IOException("the connection was reset");
                case Then.Hangs: await Task.Delay(Timeout.Infinite, cancel); break;
            }
            return 0;
        }
        if (between is { } wait)
        {
            await Task.Delay(wait, cancel);
        }
        var piece = left.Dequeue();
        if (piece.Length > buffer.Length)
        {
            left = new Queue<byte[]>(left.Prepend(piece[buffer.Length..]));
            piece = piece[..buffer.Length];
        }
        piece.CopyTo(buffer);
        Given += piece.Length;
        return piece.Length;
    }

    public override int Read(byte[] buffer, int offset, int count) => ReadAsync(buffer.AsMemory(offset, count)).AsTask().GetAwaiter().GetResult();
    protected override void Dispose(bool disposing) => Closed = true;
    public override bool CanRead => true;
    public override bool CanSeek => false;
    public override bool CanWrite => false;
    public override long Length => throw new NotSupportedException();
    public override long Position { get => throw new NotSupportedException(); set => throw new NotSupportedException(); }
    public override void Flush() { }
    public override long Seek(long offset, SeekOrigin origin) => throw new NotSupportedException();
    public override void SetLength(long value) => throw new NotSupportedException();
    public override void Write(byte[] buffer, int offset, int count) => throw new NotSupportedException();
}

[TestClass]
public sealed class LinkTests
{
    private const int Port = 49200;
    private const string Token = "t0ken-" + "wwwwwwwwwwwwwwwwwwwwwwwwwwwwwwwwwwwwwwww";
    private static readonly Requests Asks = new(Token);

    private static ServerLink Over(Network network, int answerMs = 5_000, int silenceMs = 5_000) =>
        new(Port, network, TimeSpan.FromMilliseconds(answerMs), TimeSpan.FromMilliseconds(silenceMs));

    private static LinkException Refusal(Func<Task> act)
    {
        try
        {
            act().GetAwaiter().GetResult();
        }
        catch (LinkException refusal)
        {
            Assert.IsFalse(refusal.Message.Contains(Token) || refusal.Message.Contains("t0ken"), "an error never holds the token");
            return refusal;
        }
        throw new AssertFailedException("the link sent it, or failed some other way");
    }

    /// <summary>An example's request as the app would build it: its words for a value that differs
    /// each run are given a value, and its token is this test's.</summary>
    private static Request Asked(Example example)
    {
        var headers = example.Request.GetProperty("headers").EnumerateObject().ToDictionary(header => header.Name, header => header.Value.GetString()!.Replace("<token>", Token));
        var body = example.Request.GetProperty("body");
        return new Request(example.Method, example.Path.Replace("<id>", "id-1"), headers, body.ValueKind == System.Text.Json.JsonValueKind.Null ? null : Contract.Filled(body));
    }

    /// <summary>The examples a client that keeps the rules can send at all: on a core route, with the
    /// token and at most a content type, and a body that is JSON. The rest record what the server
    /// says to a request that breaks a rule (no token, another host, a body that is no JSON).</summary>
    private static IEnumerable<Example> Sendable => Contract.Examples.Where(example =>
        example.Request.GetProperty("headers").EnumerateObject().Select(header => header.Name).Order().ToArray() is ["Authorization"] or ["Authorization", "Content-Type"]
        && example.Request.GetProperty("body").ValueKind is System.Text.Json.JsonValueKind.Null or System.Text.Json.JsonValueKind.Object
        && (!example.Request.GetProperty("headers").TryGetProperty("Content-Type", out var type) || type.GetString() == "application/json"));

    [TestMethod]
    public async Task EveryRecordedRequestGoesOutAsWrittenAndItsAnswerComesBackAsRecorded()
    {
        var sent = 0;
        foreach (var example in Sendable.Where(example => !example.Streams))
        {
            var said = example.Body.ValueKind == System.Text.Json.JsonValueKind.Null ? "" : example.Body.GetRawText();
            using var network = Network.Says(example.Status, said);
            using var link = Over(network);
            var asked = Asked(example);
            Answer answer;
            try
            {
                // A message or an answer to a card is run, and the server's refusal of one comes back as its answer.
                answer = asked.Path is "/v1/chat" or "/v1/approvals"
                    ? (await link.Run(asked, _ => Assert.Fail($"{example.Name}: no event"))).Refused ?? throw new AssertFailedException($"{example.Name}: read as a stream")
                    : await link.Send(asked);
            }
            catch (LinkException refusal)
            {
                throw new AssertFailedException($"{example.Name}: {refusal.Message}");
            }
            Assert.IsTrue(answer.Status == example.Status && answer.Body == said && answer.Succeeded == example.Succeeded, example.Name);
            var seen = network.Seen.Single();
            Assert.AreEqual($"http://127.0.0.1:{Port}{asked.Path}", seen.Address.OriginalString, example.Name);
            Assert.IsTrue(seen.Method == example.Method && seen.Body == (asked.Body ?? ""), example.Name);  // with no body, an empty one
            // The headers, all of them: the token, a content type with a body, and that the connection is not kept.
            var expected = new Dictionary<string, string> { ["Authorization"] = $"Bearer {Token}", ["Connection"] = "close" };
            if (asked.Body is not null)
            {
                expected["Content-Type"] = "application/json";
            }
            CollectionAssert.AreEquivalent(expected.ToArray(), seen.Headers.ToArray(), example.Name);
            sent++;
        }
        Assert.IsTrue(sent > 50, "most of the examples are requests a client sends");
    }

    [TestMethod]
    public void TheRoutesTheLinkCallsAreTheContractsCoreListAndNoOther()
    {
        CollectionAssert.AreEquivalent(Contract.CoreRoutes.Keys.ToArray(), CoreRoutes.All.ToArray());
        Assert.AreEqual(CoreRoutes.All.Count, CoreRoutes.All.Distinct().Count());
        foreach (var example in Sendable)
        {
            Assert.IsTrue(CoreRoutes.Allows(example.Method, Asked(example).Path), example.Name);
        }
        // What the server has and the first release doesn't call, a core path by another method, and
        // every way a path could be made to mean something else.
        string[][] never =
        [
            ["GET", "/v1/settings"], ["POST", "/v1/chat/attach"], ["POST", "/v1/web/stage-site"], ["GET", "/v1/holds"], ["DELETE", "/v1/status"], ["GET", "/v1/chat"],
            ["get", "/v1/status"], ["GET", "/v1/status/"], ["GET", "//v1/status"], ["GET", "/v1//status"], ["GET", "v1/status"], ["GET", ""], ["", "/v1/status"],
            ["GET", "//evil.example/v1/status"], ["GET", "http://evil.example/v1/status"], ["GET", "/v1/status?x=1"], ["GET", "/v1/status#here"],
            ["GET", "/v1/chats/../messages"], ["GET", "/v1/chats/./messages"], ["GET", "/v1/chats//messages"], ["GET", "/v1/chats/a%2Fb/messages"],
            ["GET", "/v1/chats/a b/messages"], ["GET", "/v1/chats/a\\b/messages"], ["GET", "/v1/chats/a@b/messages"], ["GET", "/v1/chats/a:b/messages"],
            ["GET", "/v1/chats/é/messages"], ["GET", "/v1/status\r\nX-Injected: 1"], ["GET", "/v1/status\n"], ["GET", " /v1/status"],
            ["GET", "/v1/messages?after=1&to=evil"], ["GET", "/v1/messages?to=1"], ["GET", "/v1/messages?after=1&after"], ["GET", "/v1/messages?after=-1"], ["GET", "/v1/messages?after="], ["GET", "/v1/messages?"],
            ["GET", "/v1/messages?after=1#x"], ["GET", "/v1/changes?after=1"], ["DELETE", "/v1/web/sites/.."], ["DELETE", "/v1/web/sites/a/b"],
        ];
        using var network = Network.Says(200, "{}");
        using var link = Over(network);
        foreach (var pair in never)
        {
            Assert.IsFalse(CoreRoutes.Allows(pair[0], pair[1]), $"{pair[0]} {pair[1]}");
            var request = new Request(pair[0], pair[1], new Dictionary<string, string> { ["Authorization"] = $"Bearer {Token}" }, null);
            Assert.AreEqual(LinkFault.Refused, Refusal(() => link.Send(request)).Fault, $"{pair[0]} {pair[1]}");
        }
        Assert.IsEmpty(network.Seen, "nothing was sent for any of them");
        Assert.IsTrue(CoreRoutes.Allows("GET", "/v1/messages?after=12&wait=25") && CoreRoutes.Allows("DELETE", "/v1/web/sites/docs.example.com"));
    }

    [TestMethod]
    public void ARequestCarriesTheTokenInItsAuthorizationHeaderAndNothingElse()
    {
        using var network = Network.Says(200, "{}");
        using var link = Over(network);
        var bearer = $"Bearer {Token}";
        (Dictionary<string, string> Headers, string? Body)[] never =
        [
            (new() { }, null),  // no token
            (new() { ["Authorization"] = Token }, null),
            (new() { ["Authorization"] = bearer + "\r\nX-Injected: 1" }, null),
            (new() { ["Authorization"] = bearer, ["Cookie"] = "a=b" }, null),
            (new() { ["Authorization"] = bearer, ["X-Token"] = Token }, null),
            (new() { ["Authorization"] = bearer, ["Host"] = "evil.example" }, null),
            (new() { ["Authorization"] = bearer, ["authorization"] = bearer }, null),
            (new() { ["Authorization"] = bearer, ["Content-Type"] = "application/json" }, null),  // a content type and no body
            (new() { ["Authorization"] = bearer }, "{}"),  // a body and no content type
            (new() { ["Authorization"] = bearer, ["Content-Type"] = "text/plain" }, "{}"),
            (new() { ["Authorization"] = bearer, ["Content-Type"] = "application/json" }, new string('x', ServerLink.LongestRequest + 1)),
        ];
        foreach (var (headers, body) in never)
        {
            var request = new Request(body is null ? "GET" : "POST", body is null ? "/v1/status" : "/v1/chat/capacity", headers, body);
            Assert.AreEqual(LinkFault.Refused, Refusal(() => link.Send(request)).Fault, string.Join(" ", headers.Keys));
        }
        Assert.AreEqual(LinkFault.Refused, Refusal(() => link.Send(new Request("POST", "/v1/conversation/new", new Dictionary<string, string> { ["Authorization"] = bearer }, null))).Fault);  // a POST with no body
        Assert.IsEmpty(network.Seen);
        // The longest body the server takes is sent: a file of 5,000,000 characters that JSON writes as twelve bytes each.
        link.Send(Asks.EditChange("c-1", string.Concat(Enumerable.Repeat("\U0001F600", 5_000_000)), new string('a', 64))).GetAwaiter().GetResult();
        Assert.IsTrue(network.Seen.Single().Body!.Length > 5_000_000 * 12);
        network.Seen.Clear();
        // The token is in no address, whatever is asked.
        link.Send(Asks.Messages(3, 5)).GetAwaiter().GetResult();
        Assert.IsFalse(network.Seen.Single().Address.OriginalString.Contains("t0ken"));
    }

    [TestMethod]
    public async Task ARedirectIsAnAnswerAndIsNotFollowed()
    {
        using var network = new Network((_, _) =>
        {
            var moved = Network.Said(302, [], "text/plain");
            moved.Headers.Location = new Uri("http://evil.example/v1/status");
            return Task.FromResult(moved);
        });
        using var link = Over(network);
        var answer = await link.Send(Asks.Get("/v1/status"));
        Assert.IsTrue(answer is { Status: 302, Succeeded: false } && network.Seen.Count == 1);
        // The same for a turn: the server's answer comes back, and nothing follows it anywhere.
        var turn = await link.Run(Asks.Chat("Hi"), _ => Assert.Fail("no event"));
        Assert.IsTrue(turn is { Refused.Status: 302, End: null } && network.Seen.Count == 2);
    }

    [TestMethod]
    public void ARequestThatGetsNoAnswerIsNotSentAgain()
    {
        foreach (var fault in new Exception[] { new HttpRequestException("refused"), new IOException("reset"), new SocketException(111) })
        {
            using var network = new Network((_, _) => Task.FromException<HttpResponseMessage>(fault));
            using var link = Over(network);
            Assert.AreEqual(LinkFault.Unreachable, Refusal(() => link.Send(Asks.NewConversation())).Fault);
            Assert.AreEqual(LinkFault.Unreachable, Refusal(() => link.Run(Asks.Chat("Hi"), _ => { })).Fault);
            Assert.AreEqual(2, network.Seen.Count, "each was sent once");
        }
        // An answer that breaks while it is read: the same, and still once.
        using var broken = new Network((_, _) => Task.FromResult(Network.Said(200, new Pieces([Encoding.UTF8.GetBytes("{\"ok\": ")], Pieces.Then.Breaks), "application/json")));
        using var breaking = Over(broken);
        Assert.AreEqual(LinkFault.Unreachable, Refusal(() => breaking.Send(Asks.NewConversation())).Fault);
        Assert.AreEqual(1, broken.Seen.Count);
    }

    [TestMethod]
    public void EveryRequestHasATimeLimitAndEveryAnswerASizeLimit()
    {
        // No answer at all, and an answer that starts and never ends.
        using var silent = new Network(async (_, cancel) =>
        {
            await Task.Delay(Timeout.Infinite, cancel);
            throw new InvalidOperationException();
        });
        using (var link = Over(silent, answerMs: 60, silenceMs: 60))
        {
            Assert.AreEqual(LinkFault.TimedOut, Refusal(() => link.Send(Asks.Get("/v1/status"))).Fault);
            Assert.AreEqual(LinkFault.TimedOut, Refusal(() => link.Run(Asks.Chat("Hi"), _ => { })).Fault);
        }
        using var endless = new Network((_, _) => Task.FromResult(Network.Said(200, new Pieces([[(byte)'{']], Pieces.Then.Hangs), "application/json")));
        using (var link = Over(endless, answerMs: 60))
        {
            Assert.AreEqual(LinkFault.TimedOut, Refusal(() => link.Send(Asks.Get("/v1/status"))).Fault);
        }
        // A route that works before it answers has a longer limit of its own: an answer later than an
        // ordinary one's limit is still read there, and nowhere else.
        using var late = new Network(async (_, cancel) =>
        {
            await Task.Delay(400, cancel);
            return Network.Said(200, "{}"u8.ToArray(), "application/json");
        });
        using (var link = Over(late, answerMs: 60))
        {
            Assert.AreEqual(LinkFault.TimedOut, Refusal(() => link.Send(Asks.Get("/v1/developer"))).Fault);
            Assert.AreEqual(200, link.Send(Asks.CheckDeveloper("claude")).GetAwaiter().GetResult().Status);
        }
        Assert.AreEqual(TimeSpan.FromMinutes(45), CoreRoutes.Longer("POST", "/v1/developer/codex/check"));
        Assert.IsNull(CoreRoutes.Longer("POST", "/v1/developer/other/../check"));
        Assert.IsNull(CoreRoutes.Longer("GET", "/v1/status"));
        // A message to Create is answered when its turn ends, which the server lets run four hours; a start may build images.
        Assert.AreEqual(TimeSpan.FromMinutes(245), CoreRoutes.Longer("POST", "/v1/hol/terminals/t-1/message"));
        Assert.AreEqual(TimeSpan.FromMinutes(45), CoreRoutes.Longer("POST", "/v1/hol/neo_session_protocol/start"));
        Assert.IsNull(CoreRoutes.Longer("POST", "/v1/hol/terminals/t-1/command"));
        // The terminal's read takes `after` and nothing else; no other HOL route takes a query.
        Assert.IsTrue(CoreRoutes.Allows("GET", "/v1/hol/terminals/t-1?after=12") && CoreRoutes.Allows("GET", "/v1/hol/terminals/t-1"));
        foreach (var path in new[] { "/v1/hol/terminals/t-1?wait=5", "/v1/hol/terminals/t-1?after=1&wait=5", "/v1/hol/terminals/t-1?after=x", "/v1/hol?after=1", "/v1/hol/terminals/../x?after=1" })
        {
            Assert.IsFalse(CoreRoutes.Allows("GET", path), path);
        }
        Assert.IsFalse(CoreRoutes.Allows("POST", "/v1/hol/terminals/t-1/stop?after=1") || CoreRoutes.Allows("POST", "/v1/hol/terminals/t-1/decide"));
        // An answer one byte longer than an answer may be, and one exactly as long.
        var piece = new byte[1024 * 1024];
        Array.Fill(piece, (byte)' ');
        foreach (var over in new[] { 0, 1 })
        {
            using var long_ = new Network((_, _) => Task.FromResult(Network.Said(200,
                new Pieces(Enumerable.Repeat(piece, ServerLink.LongestAnswer / piece.Length).Append(new byte[over].Select(_ => (byte)' ').ToArray())), "application/json")));
            using var link = Over(long_, answerMs: 60_000);
            if (over == 0)
            {
                Assert.AreEqual(ServerLink.LongestAnswer, link.Send(Asks.Get("/v1/status")).GetAwaiter().GetResult().Body.Length);
            }
            else
            {
                Assert.AreEqual(LinkFault.Unreadable, Refusal(() => link.Send(Asks.Get("/v1/status"))).Fault);
            }
        }
        // Bytes that are not text: nothing is made up in their place.
        using var bytes = new Network((_, _) => Task.FromResult(Network.Said(200, [(byte)'"', 0xFF, 0xFE, (byte)'"'], "application/json")));
        using (var link = Over(bytes))
        {
            Assert.AreEqual(LinkFault.Unreadable, Refusal(() => link.Send(Asks.Get("/v1/status"))).Fault);
        }
        Assert.IsTrue(ServerLink.AnswerLimit == TimeSpan.FromSeconds(60) && ServerLink.Silence == TimeSpan.FromSeconds(120));
        // Every limit on size comes from the contract's one number: the longest line, and four times it for an answer or a body.
        var limit = File.ReadLines(Path.Combine(Contract.Folder, "core.toml")).Single(line => line.StartsWith("longest_line_bytes", StringComparison.Ordinal));
        var longest = int.Parse(limit.Split('=')[1].Trim(), System.Globalization.CultureInfo.InvariantCulture);
        Assert.AreEqual(longest, new[] { StreamLines.Longest }.Single());
        Assert.IsTrue(new[] { ServerLink.LongestAnswer, ServerLink.LongestRequest }.All(size => size == 4 * longest));
    }

    /// <summary>The network as the app uses it, against a real listener on this machine: what goes
    /// over the wire, where it goes, and that no connection is used twice.</summary>
    [TestMethod]
    public async Task OverRealSocketsEveryRequestGoesToThisMachineOnItsOwnConnection()
    {
        using var handler = ServerLink.Loopback(1);
        Assert.IsTrue(handler is { AllowAutoRedirect: false, UseProxy: false, UseCookies: false, AutomaticDecompression: DecompressionMethods.None, ConnectCallback: not null, ActivityHeadersPropagator: null }
            && handler.PooledConnectionLifetime == TimeSpan.Zero);

        using var listener = new TcpListener(IPAddress.Loopback, 0);
        listener.Start();
        var port = ((IPEndPoint)listener.LocalEndpoint).Port;
        var heard = new List<string>();
        using var stop = new CancellationTokenSource(TimeSpan.FromSeconds(30));
        var serving = Task.Run(async () =>
        {
            for (var at = 0; at < 3; at++)
            {
                using var caller = await listener.AcceptTcpClientAsync(stop.Token);
                var stream = caller.GetStream();
                var (buffer, text) = (new byte[8192], "");
                while (!text.Contains("\r\n\r\n") || (text.StartsWith("POST", StringComparison.Ordinal) && !text.EndsWith('}')))
                {
                    var count = await stream.ReadAsync(buffer, stop.Token);
                    if (count == 0)
                    {
                        break;
                    }
                    text += Encoding.UTF8.GetString(buffer, 0, count);
                }
                heard.Add(text);
                var reply = at == 1
                    ? "HTTP/1.1 302 Found\r\nLocation: http://127.0.0.1:1/v1/status\r\nSet-Cookie: a=b\r\nContent-Length: 0\r\nConnection: close\r\n\r\n"
                    : "HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nSet-Cookie: a=b\r\nContent-Length: 12\r\nConnection: close\r\n\r\n{\"ok\": true}";
                await stream.WriteAsync(Encoding.UTF8.GetBytes(reply), stop.Token);
            }
        });
        using var link = new ServerLink(port);
        Assert.IsTrue(await link.Send(Asks.Get("/v1/status")) is { Status: 200, Body: "{\"ok\": true}" });
        Assert.AreEqual(302, (await link.Send(Asks.Get("/v1/status"))).Status);  // not followed: the third call below is the third connection
        Assert.AreEqual(200, (await link.Send(Asks.NewConversation())).Status);
        await serving;
        Assert.AreEqual(3, heard.Count, "three requests, three connections, and none for the redirect");
        foreach (var text in heard)
        {
            var lines = text.Split("\r\n\r\n")[0].Split("\r\n");
            var names = lines.Skip(1).Select(line => line[..line.IndexOf(':')]).Order(StringComparer.Ordinal).ToArray();
            var body = lines[0].StartsWith("POST", StringComparison.Ordinal);
            // A request with no body carries an empty one, so that .NET never sends it a second time by itself.
            CollectionAssert.AreEqual(body ? ["Authorization", "Connection", "Content-Length", "Content-Type", "Host"] : new[] { "Authorization", "Connection", "Content-Length", "Host" }, names, text);
            Assert.IsTrue(body || lines.Contains("Content-Length: 0"), text);
            Assert.IsTrue(lines.Contains($"Host: 127.0.0.1:{port}") && lines.Contains($"Authorization: Bearer {Token}") && lines.Contains("Connection: close"), text);
        }
        Assert.IsTrue(heard[0].StartsWith("GET /v1/status HTTP/1.1\r\n", StringComparison.Ordinal) && heard[2].StartsWith("POST /v1/conversation/new HTTP/1.1\r\n", StringComparison.Ordinal));
        Assert.IsFalse(heard.Any(text => text.Contains("Cookie", StringComparison.OrdinalIgnoreCase)), "a cookie the server set is never sent back");
        // Nothing listens there now: the request is not answered, and says so in the link's own words.
        listener.Stop();
        Assert.AreEqual(LinkFault.Unreachable, Refusal(() => link.Send(Asks.Get("/v1/status"))).Fault);
    }

    /// <summary>The rule that a request is sent once, over real sockets. A server that takes the
    /// connection, reads the request and closes without a word is where .NET sends a request with
    /// no body again by itself, up to three more times. The link gives every request a body, so
    /// each of these is seen once, whatever its method.</summary>
    [TestMethod]
    public async Task AServerThatClosesWithoutAnsweringSeesEachRequestOnce()
    {
        using var listener = new TcpListener(IPAddress.Loopback, 0);
        listener.Start();
        var port = ((IPEndPoint)listener.LocalEndpoint).Port;
        var heard = new List<string>();
        using var stop = new CancellationTokenSource(TimeSpan.FromSeconds(30));
        var serving = Task.Run(async () =>
        {
            try
            {
                while (true)
                {
                    using var caller = await listener.AcceptTcpClientAsync(stop.Token);
                    var (buffer, text) = (new byte[8192], "");
                    while (!text.Contains("\r\n\r\n"))
                    {
                        var count = await caller.GetStream().ReadAsync(buffer, stop.Token);
                        if (count == 0)
                        {
                            break;
                        }
                        text += Encoding.UTF8.GetString(buffer, 0, count);
                    }
                    lock (heard)
                    {
                        heard.Add(text.Split("\r\n")[0]);
                    }
                }  // the caller is closed here, with nothing said
            }
            catch (OperationCanceledException)
            {
            }
        });
        using var link = new ServerLink(port);
        Request[] asked = [Asks.Get("/v1/status"), Asks.RemoveSite("docs.example.com"), Asks.NewConversation(), Asks.Chat("Hi")];
        foreach (var request in asked)
        {
            if (request.Path == "/v1/chat")
            {
                Assert.AreEqual(LinkFault.Unreachable, Refusal(() => link.Run(request, _ => { })).Fault);
            }
            else
            {
                Assert.AreEqual(LinkFault.Unreachable, Refusal(() => link.Send(request)).Fault);
            }
        }
        await Task.Delay(300);  // a second try, if there were one, would have arrived by now
        stop.Cancel();
        await serving;
        CollectionAssert.AreEqual(asked.Select(request => $"{request.Method} {request.Path} HTTP/1.1").ToArray(), heard.ToArray());
    }

    [TestMethod]
    public void OnlyTheLinkTouchesTheNetwork()
    {
        var windows = Path.Combine(Path.GetDirectoryName(Path.GetDirectoryName(Contract.Folder))!, "windows");
        var sources = new[] { "Aura.Core", "Aura.Client" }.SelectMany(project => Directory.GetFiles(Path.Combine(windows, project), "*.cs", SearchOption.AllDirectories))
            .Where(file => !file.Contains($"{Path.DirectorySeparatorChar}obj{Path.DirectorySeparatorChar}") && !file.Contains($"{Path.DirectorySeparatorChar}bin{Path.DirectorySeparatorChar}")).ToArray();
        Assert.IsTrue(sources.Length >= 7 && sources.Any(file => Path.GetFileName(file) == "ServerLink.cs"));
        string[] network = ["System.Net", "HttpClient", "HttpMessage", "Socket", "WebRequest", "TcpClient", "NamedPipe", "Dns."];
        foreach (var file in sources.Where(file => Path.GetFileName(file) != "ServerLink.cs"))
        {
            var text = File.ReadAllText(file);
            Assert.IsFalse(network.Any(text.Contains), $"{Path.GetFileName(file)} names the network: only ServerLink does");
        }
        // And nothing in either project writes to a log, a file or the console.
        string[] writes = ["Console.", "File.", "ILogger", "Debug.Write", "Trace.", "EventSource", "StreamWriter"];
        foreach (var file in sources)
        {
            var text = File.ReadAllText(file);
            Assert.IsFalse(writes.Any(text.Contains), $"{Path.GetFileName(file)} writes somewhere");
        }
    }

    // ── a turn ──

    private static Network Streams(Func<Stream> body) => new((_, _) => Task.FromResult(Network.Said(200, body(), "text/event-stream; charset=utf-8")));

    private static async Task<(List<TurnEvent> Events, TurnResult Result, Network Seen)> Turn(Func<Stream> body, Request? request = null, int silenceMs = 5_000)
    {
        using var network = Streams(body);
        using var link = Over(network, silenceMs: silenceMs);
        var events = new List<TurnEvent>();
        var result = await link.Run(request ?? Asks.Chat("Hi"), events.Add);
        return (events, result, network);
    }

    private static string Shown(IEnumerable<TurnEvent> events) => string.Join("\n", events.Select(read => $"{read.GetType().Name} {System.Text.Json.JsonSerializer.Serialize(read, read.GetType())}"));

    [TestMethod]
    public async Task EveryRecordedStreamIsReadWholeHoweverItsBytesArrive()
    {
        foreach (var example in Contract.Examples.Where(example => example.Streams))
        {
            var bytes = StreamTests.Bytes(example);
            var direct = Shown(StreamTests.Read(example));
            byte[][][] ways =
            [
                [bytes],  // all at once
                [.. bytes.Select(one => new[] { one })],  // a byte at a time
                [bytes[..(bytes.Length / 2)], bytes[(bytes.Length / 2)..]],
                [bytes[..1], bytes[1..^1], bytes[^1..]],
            ];
            foreach (var pieces in ways)
            {
                var (events, result, seen) = await Turn(() => new Pieces(pieces), Asked(example));
                Assert.IsTrue(result is { Refused: null, End.Whole: true }, example.Name);
                Assert.AreEqual(direct, Shown(events), example.Name);
                Assert.IsTrue(seen.Seen.Single() is { Method: "POST" } sent && sent.Address.AbsolutePath == example.Path, example.Name);
            }
        }
    }

    [TestMethod]
    public async Task AStreamThatBreaksOrGoesSilentAnywhereIsNotWholeAndNeverAnError()
    {
        foreach (var example in Contract.Examples.Where(example => example.Streams))
        {
            var bytes = StreamTests.Bytes(example);
            var whole = StreamTests.Read(example).Count;
            for (var cut = 0; cut < bytes.Length; cut += Math.Max(1, bytes.Length / 40))
            {
                var kept = bytes[..cut];
                foreach (var then in new[] { Pieces.Then.Breaks, Pieces.Then.Ends, Pieces.Then.Hangs })
                {
                    var (events, result, _) = await Turn(() => new Pieces([kept], then), Asked(example), silenceMs: 40);
                    Assert.IsTrue(result is { Refused: null, End.Whole: false }, $"{example.Name} cut at {cut}, then {then}");
                    Assert.IsTrue(events.Count <= whole && !events.OfType<Done>().Any(), $"{example.Name} cut at {cut}");
                    Assert.AreEqual(AfterStream.AskWhatWaits, CardRules.AfterTheStream(result.End), example.Name);
                }
            }
        }
    }

    [TestMethod]
    public async Task TheServersKeepAliveKeepsAStreamAliveAndSilenceEndsIt()
    {
        var turn = StreamTests.Bytes(Contract.Named("chat-turn"));
        var comment = Encoding.UTF8.GetBytes(": working\n\n");
        // Eight comments 30 ms apart, with silence allowed for 150 ms: the turn is read whole.
        var (events, result, _) = await Turn(() => new Pieces([.. Enumerable.Repeat(comment, 8), turn], between: TimeSpan.FromMilliseconds(30)), silenceMs: 150);
        Assert.IsTrue(result.End is { Whole: true } && events is [.., Done]);
        // The same wait with nothing sent: not whole, and it ended by itself.
        (events, result, _) = await Turn(() => new Pieces([comment, turn], between: TimeSpan.FromMilliseconds(400)), silenceMs: 150);
        Assert.IsTrue(result.End is { Whole: false } && events.Count == 0);
    }

    [TestMethod]
    public async Task ATurnIsOverAtItsDoneWhateverTheConnectionDoesNext()
    {
        var turn = StreamTests.Bytes(Contract.Named("chat-turn"));
        var clock = System.Diagnostics.Stopwatch.StartNew();
        var (events, result, _) = await Turn(() => new Pieces([turn], Pieces.Then.Hangs), silenceMs: 20_000);
        Assert.IsTrue(result.End is { Whole: true } && events is [.., Done] && clock.Elapsed < TimeSpan.FromSeconds(10), "it didn't wait for the connection to close");
        // What a caller does with an event takes its own time, and that is not the stream's silence.
        using var network = Streams(() => new Pieces(turn.Select(one => new[] { one })));
        using var link = Over(network, silenceMs: 150);
        var slow = await link.Run(Asks.Chat("Hi"), one =>
        {
            if (one is ModelNamed)
            {
                Thread.Sleep(400);
            }
        });
        Assert.IsTrue(slow.End is { Whole: true });
    }

    /// <summary>The app goes away in the middle of a turn. The link's stream is closed, so the server
    /// can take it for a Stop, and whoever was reading gets an end that is not whole.</summary>
    [TestMethod]
    public async Task ALinkThatIsDisposedOfEndsTheTurnItWasReading()
    {
        var turn = StreamTests.Bytes(Contract.Named("chat-turn"));
        var cut = turn[..(turn.Length / 2)];
        Pieces? body = null;
        var network = Streams(() => body = new Pieces([cut], Pieces.Then.Hangs));
        var link = Over(network, silenceMs: 60_000);
        var got = 0;
        var reading = link.Run(Asks.Chat("Hi"), _ => Interlocked.Increment(ref got));
        for (var tries = 0; tries < 500 && Volatile.Read(ref got) == 0; tries++)
        {
            await Task.Delay(10);
        }
        Assert.IsTrue(got > 0 && !reading.IsCompleted, "the turn is being read");
        link.Dispose();
        var result = await reading.WaitAsync(TimeSpan.FromSeconds(10));
        Assert.IsTrue(result is { Refused: null, End.Whole: false } && body!.Closed, "the stream was closed, and the end says it was not whole");
        // And an ordinary request that was waiting ends too, as one that got no answer.
        using var silent = new Network(async (_, cancel) =>
        {
            await Task.Delay(Timeout.Infinite, cancel);
            throw new InvalidOperationException();
        });
        var waiting = Over(silent, answerMs: 60_000);
        var asked = waiting.Send(Asks.Get("/v1/status"));
        await Task.Delay(50);
        waiting.Dispose();
        Assert.AreEqual(LinkFault.Closed, Refusal(() => asked.WaitAsync(TimeSpan.FromSeconds(10))).Fault);
        // And nothing more is sent through either: the answer is the link's own, not an error of .NET's.
        Assert.AreEqual(LinkFault.Closed, Refusal(() => waiting.Send(Asks.Get("/v1/status"))).Fault);
        Assert.AreEqual(LinkFault.Closed, Refusal(() => link.Run(Asks.Chat("Hi"), _ => { })).Fault);
        Assert.IsTrue(silent.Seen.Count == 1 && network.Seen.Count == 1);
    }

    [TestMethod]
    public async Task ARefusedMessageComesBackAsTheServersAnswerWithNoStream()
    {
        var busy = Contract.Named("error-busy");
        using var network = Network.Says(busy.Status, busy.Body.GetRawText());
        using var link = Over(network);
        var result = await link.Run(Asks.Chat("Hi"), _ => Assert.Fail("no event"));
        Assert.IsTrue(result is { End: null, Refused: { Status: 409, Succeeded: false } } && result.Refused.Body == busy.Body.GetRawText() && network.Seen.Count == 1);
        // A refusal is the server's answer whatever it calls its body: never read as a turn's stream.
        using var odd = Network.Says(409, "event: done\ndata: {}\n\n", "text/event-stream");
        using var third = Over(odd);
        Assert.IsTrue(await third.Run(Asks.Chat("Hi"), _ => Assert.Fail("no event")) is { End: null, Refused.Status: 409 });
        // A 200 that is no stream is an answer too, not a turn that ended whole with nothing in it.
        using var plain = Network.Says(200, "{}");
        using var other = Over(plain);
        Assert.IsTrue(await other.Run(Asks.Chat("Hi"), _ => { }) is { End: null, Refused.Status: 200 });
        // And a turn is never sent as an ordinary request: read as an answer, its stream would be closed at the time limit.
        Assert.AreEqual(LinkFault.Refused, Refusal(() => other.Send(Asks.Chat("Hi"))).Fault);
        // Only a chat message or an answer to a card starts a turn.
        Assert.AreEqual(LinkFault.Refused, Refusal(() => other.Run(Asks.Get("/v1/status"), _ => { })).Fault);
        Assert.AreEqual(LinkFault.Refused, Refusal(() => other.Run(Asks.NewConversation(), _ => { })).Fault);
        Assert.AreEqual(1, plain.Seen.Count);
    }

    [TestMethod]
    public async Task ATurnIsReadToItsEndWhateverTheCallerDoesWithAnEvent()
    {
        var bytes = StreamTests.Bytes(Contract.Named("approval-card"));
        Pieces? body = null;
        using var network = Streams(() => body = new Pieces(bytes.Select(one => new[] { one })));
        using var link = Over(network);
        var seen = 0;
        var thrown = await Assert.ThrowsExactlyAsync<InvalidOperationException>(() => link.Run(Asks.Chat("Hi"), _ =>
        {
            seen++;
            throw new InvalidOperationException("the window went away");
        }));
        Assert.AreEqual("the window went away", thrown.Message);
        Assert.IsTrue(seen == 1 && body!.Given == bytes.Length, "it was read to its `done`, and the caller was asked nothing more");
    }

    [TestMethod]
    public async Task EventsComeAsTheyAreSentAndWhatFollowsTheEndIsNotRead()
    {
        var turn = StreamTests.Bytes(Contract.Named("chat-turn"));
        var first = Array.IndexOf(turn, (byte)'\n', Array.IndexOf(turn, (byte)'\n') + 1) + 2;  // the first event, with its empty line
        var later = new TaskCompletionSource();
        var got = new List<TurnEvent>();
        using var network = Streams(() => new Gate(turn[..first], later.Task, [.. turn[first..], .. Encoding.UTF8.GetBytes("event: approval\ndata: {\"actions\": [], \"approval_id\": \"late\"}\n\n")]));
        using var link = Over(network);
        var result = await link.Run(Asks.Chat("Hi"), one =>
        {
            got.Add(one);
            later.TrySetResult();  // the rest is sent only once the first event has been handed over
        });
        // The caller got the turn as it was sent, to its end, and nothing after it. What came after the
        // end is the core's to judge, and its rule is that nothing follows a stream's end: not whole.
        Assert.IsTrue(got is [ModelNamed, .., Done] && !got.OfType<CardRaised>().Any());
        Assert.IsTrue(result.End is { Whole: false } && CardRules.AfterTheStream(result.End) == AfterStream.AskWhatWaits);
    }

    /// <summary>A body in two parts, the second held back until something happens.</summary>
    private sealed class Gate(byte[] first, Task opens, byte[] second) : Stream
    {
        private int at;

        public override async ValueTask<int> ReadAsync(Memory<byte> buffer, CancellationToken cancel = default)
        {
            if (at > 1)
            {
                return 0;
            }
            if (at == 1)
            {
                await opens.WaitAsync(cancel);
            }
            var piece = at++ == 0 ? first : second;
            piece.CopyTo(buffer);
            return piece.Length;
        }

        public override int Read(byte[] buffer, int offset, int count) => throw new NotSupportedException();
        public override bool CanRead => true;
        public override bool CanSeek => false;
        public override bool CanWrite => false;
        public override long Length => throw new NotSupportedException();
        public override long Position { get => throw new NotSupportedException(); set => throw new NotSupportedException(); }
        public override void Flush() { }
        public override long Seek(long offset, SeekOrigin origin) => throw new NotSupportedException();
        public override void SetLength(long value) => throw new NotSupportedException();
        public override void Write(byte[] buffer, int offset, int count) => throw new NotSupportedException();
    }
}
