using System.Net;
using System.Net.Sockets;
using System.Text;
using Aura.Core;

namespace Aura.Client;

/// <summary>What the server said to one request: the status, and the body as text. The core's
/// types read the body.</summary>
public sealed record Answer(int Status, string Body)
{
    public bool Succeeded => Status is >= 200 and < 300;
}

/// <summary>How a request went wrong on the way, where the server gave no answer the app can use.</summary>
public enum LinkFault
{
    /// <summary>The link would not send it: nothing left this program.</summary>
    Refused,
    /// <summary>No server took the connection, or it broke before an answer came.</summary>
    Unreachable,
    /// <summary>The answer did not come, or did not finish, in the time a request has.</summary>
    TimedOut,
    /// <summary>The answer was longer than an answer may be, or was not text.</summary>
    Unreadable,
    /// <summary>The link was disposed of: the app is going away, and what it had open was given up.</summary>
    Closed,
}

/// <summary>A request that got no answer. Its message is one of the link's own sentences: never the
/// request, its body, the token, or anything the server sent.</summary>
public sealed class LinkException(LinkFault fault, string why) : Exception(why)
{
    public LinkFault Fault { get; } = fault;
}

/// <summary>How a turn went: the server refused the request with an ordinary answer, or it streamed
/// the turn and this is how the stream ended. Exactly one of the two is set.</summary>
public sealed record TurnResult(Answer? Refused, StreamEnd? End);

/// <summary>The one class that touches the network (the Windows client design, 2026-12-26). It sends
/// a request the core built and hands back what the server said, and it decides nothing the core
/// decides. What it holds to, whoever calls it:
/// <list type="bullet">
/// <item>It reaches 127.0.0.1 on the port it was given and nothing else. The connection is made here,
/// to that address, so no name is ever looked up; no redirect is followed, no proxy is used, and no
/// cookie is kept.</item>
/// <item>Only a route of the contract's core list is called (<see cref="CoreRoutes"/>).</item>
/// <item>The token goes in the Authorization header and nowhere else, and neither it nor a body is
/// ever written to a log, to disk or into an error.</item>
/// <item>A request is sent once. Nothing is sent again by itself, a chat message and an answer to a
/// card included. Each request has its own connection, and each carries a body, if only an empty
/// one: .NET sends a request with no body again when the server closes before it answers (the
/// security review, 2026-12-26).</item>
/// <item>Every request has a time limit and every answer a size limit.</item>
/// </list>
/// It is handed the port and the token's requests by whoever starts it, and finds neither itself.</summary>
public sealed class ServerLink : IDisposable
{
    /// <summary>How long an ordinary request may take, unless another limit is given.</summary>
    public static readonly TimeSpan AnswerLimit = TimeSpan.FromSeconds(60);

    /// <summary>How long a turn's stream may say nothing before it is taken as broken: six of the
    /// server's keep-alive comments, which come every twenty seconds (Aura's review, 2026-12-26).
    /// The app asks what waits after such a stream, so ending it early is safe.</summary>
    public static readonly TimeSpan Silence = TimeSpan.FromSeconds(120);

    /// <summary>The longest answer taken, in bytes: four times the contract's one number, the longest
    /// line of a stream (`[limits]` in contract/v1/core.toml). An event is one line; an answer can be
    /// longer, because a change read back holds a file's earlier content and what it holds now, and
    /// the app can itself save a file of 5,000,000 characters (Aura's review, 2026-12-26).</summary>
    public const int LongestAnswer = 4 * StreamLines.Longest;

    /// <summary>The longest body sent, in bytes. The longest thing the app sends is the person's own
    /// version of a file (<see cref="Requests.EditChange"/>): the server takes 5,000,000 characters
    /// there, and JSON as .NET writes it may take twelve bytes for one (a character outside the
    /// basic plane is written as two escapes). So four times the contract's one number, as for an
    /// answer: room for that, and a limit all the same (code review, 2026-12-26).</summary>
    public const int LongestRequest = 4 * StreamLines.Longest;

    private static readonly UTF8Encoding Text = new(encoderShouldEmitUTF8Identifier: false, throwOnInvalidBytes: true);
    private readonly HttpMessageInvoker http;
    private readonly CancellationTokenSource gone = new();  // cancelled when the link is disposed of: nothing it started outlives it
    private readonly int port;
    private readonly TimeSpan answerLimit;
    private readonly TimeSpan silence;

    public ServerLink(int port) : this(port, Loopback(port), AnswerLimit, Silence)
    {
    }

    /// <summary>For the tests: the same link over a stand-in for the network, with limits a test can wait for.</summary>
    internal ServerLink(int port, HttpMessageHandler network, TimeSpan answerLimit, TimeSpan silence)
    {
        if (port is < 1 or > 65535)
        {
            network.Dispose();
            throw new ArgumentOutOfRangeException(nameof(port), "A port is a number from 1 to 65535.");
        }
        this.port = port;
        this.answerLimit = answerLimit;
        this.silence = silence;
        http = new HttpMessageInvoker(network, disposeHandler: true);
    }

    /// <summary>The network as the app uses it. Whatever address a request carries, the connection
    /// goes to 127.0.0.1 and this port: it is made here, from the address itself, with no lookup.</summary>
    internal static SocketsHttpHandler Loopback(int port) => new()
    {
        AllowAutoRedirect = false,
        UseProxy = false,
        UseCookies = false,
        AutomaticDecompression = DecompressionMethods.None,
        ActivityHeadersPropagator = null,  // no tracing header is ever added beside the request's own two
        ConnectTimeout = TimeSpan.FromSeconds(10),
        PooledConnectionLifetime = TimeSpan.Zero,  // one request for each connection: none is kept to be used again
        ConnectCallback = async (_, cancel) =>
        {
            var socket = new Socket(AddressFamily.InterNetwork, SocketType.Stream, ProtocolType.Tcp) { NoDelay = true };
            try
            {
                await socket.ConnectAsync(new IPEndPoint(IPAddress.Loopback, port), cancel);
                return new NetworkStream(socket, ownsSocket: true);
            }
            catch
            {
                socket.Dispose();
                throw;
            }
        },
    };

    /// <summary>Send a request and read the whole answer. An answer with any status comes back as an
    /// <see cref="Answer"/>: a refusal is the server's word, and the core's types read it. A request
    /// that got no answer is a <see cref="LinkException"/>, and it is not sent again.</summary>
    public async Task<Answer> Send(Request request, CancellationToken cancel = default)
    {
        if (request is { Method: "POST", Path: "/v1/chat" or "/v1/approvals" })
        {
            // Read as an answer, a turn's stream would be closed at the time limit, which the server takes for a Stop.
            throw new LinkException(LinkFault.Refused, "A chat message or an answer to a card starts a turn: it is run, not sent.");
        }
        StillOpen();
        using var message = Message(request);
        using var limit = CancellationTokenSource.CreateLinkedTokenSource(cancel, gone.Token);
        // A route that does real work before it answers has its own, longer limit; every request has one.
        limit.CancelAfter(CoreRoutes.Longer(request.Method, request.Path) is { } longer && longer > answerLimit ? longer : answerLimit);
        try
        {
            using var response = await http.SendAsync(message, limit.Token);
            return new Answer((int)response.StatusCode, await Read(response, limit.Token));
        }
        catch (Exception fault) when (Left(fault))
        {
            throw Closed();
        }
        catch (OperationCanceledException) when (!cancel.IsCancellationRequested)
        {
            throw new LinkException(LinkFault.TimedOut, "The server didn't answer in time.");
        }
        catch (Exception fault) when (fault is HttpRequestException or IOException or SocketException)
        {
            throw new LinkException(LinkFault.Unreachable, "The server couldn't be reached, or the connection broke before it answered.");
        }
    }

    /// <summary>Send a chat message or an answer to a card and read its turn. Each event goes to
    /// <paramref name="each"/> as it comes, and the result says how the stream ended, however it
    /// ended: a stream that broke, went silent or stopped short is one that was not whole, and the
    /// store then asks what waits. Where the server refuses the request (a 409, a 422) there is no
    /// stream, and the result holds that answer.
    ///
    /// The stream is read to its `done` and is never closed early: the server takes a client that
    /// goes away for a Stop and drops the turn's card. So there is nothing here to cancel a turn
    /// with. A Stop is its own request (<see cref="Requests.Stop"/>), sent while this goes on
    /// reading; and if <paramref name="each"/> throws, the reading goes on to the end and the error
    /// is thrown then. The one early end is the link itself being disposed of, when the app goes
    /// away: the stream is closed then, the server takes that for a Stop, and the result says the
    /// stream was not whole. Disposing of the network alone would leave the stream open and being
    /// read (found by the test against a real server, 2026-12-26).</summary>
    public async Task<TurnResult> Run(Request request, Action<TurnEvent> each)
    {
        if (request is not { Method: "POST", Path: "/v1/chat" or "/v1/approvals" })
        {
            throw new LinkException(LinkFault.Refused, "Only a chat message or an answer to a card starts a turn.");
        }
        StillOpen();
        using var message = Message(request);
        using var quiet = CancellationTokenSource.CreateLinkedTokenSource(gone.Token);
        quiet.CancelAfter(silence);
        var reader = new TurnReader();
        Exception? thrown = null;
        HttpResponseMessage response;
        try
        {
            response = await http.SendAsync(message, quiet.Token);
        }
        catch (Exception fault) when (Left(fault))
        {
            throw Closed();
        }
        catch (OperationCanceledException)
        {
            // Whether the server took the request is not known. It is not sent again: the store asks what waits.
            throw new LinkException(LinkFault.TimedOut, "The server didn't answer in time.");
        }
        catch (Exception fault) when (fault is HttpRequestException or IOException or SocketException)
        {
            throw new LinkException(LinkFault.Unreachable, "The server couldn't be reached, or the connection broke before it answered.");
        }
        using var answered = response;
        if (response.StatusCode != HttpStatusCode.OK || response.Content.Headers.ContentType?.MediaType != "text/event-stream")
        {
            using var limit = CancellationTokenSource.CreateLinkedTokenSource(gone.Token);
            limit.CancelAfter(answerLimit);
            try
            {
                return new TurnResult(new Answer((int)response.StatusCode, await Read(response, limit.Token)), null);
            }
            catch (Exception fault) when (Left(fault))
            {
                throw Closed();
            }
            catch (OperationCanceledException)
            {
                throw new LinkException(LinkFault.TimedOut, "The server didn't answer in time.");
            }
            catch (Exception fault) when (fault is HttpRequestException or IOException or SocketException)
            {
                throw new LinkException(LinkFault.Unreachable, "The server couldn't be reached, or the connection broke before it answered.");
            }
        }
        try
        {
            await using var stream = await response.Content.ReadAsStreamAsync(quiet.Token);
            var buffer = new byte[16 * 1024];
            var done = false;
            while (!done)
            {
                quiet.CancelAfter(silence);  // from now: each wait for more may be only so long
                var count = await stream.ReadAsync(buffer, quiet.Token);
                quiet.CancelAfter(Timeout.InfiniteTimeSpan);  // what the caller does with an event is not the stream's silence
                if (count == 0)
                {
                    break;
                }
                foreach (var one in reader.Take(buffer.AsSpan(0, count)))
                {
                    try
                    {
                        if (thrown is null)
                        {
                            each(one);
                        }
                    }
                    catch (Exception fault)
                    {
                        thrown = fault;
                    }
                    if (one is Done)
                    {
                        done = true;  // the turn is over: what follows its end is not read
                        break;
                    }
                }
            }
        }
        catch (Exception fault) when (fault is OperationCanceledException or HttpRequestException or IOException or SocketException or ObjectDisposedException)
        {
            // Broken, silent or unreadable: the end says the stream was not whole, and that is the answer.
        }
        if (thrown is not null)
        {
            System.Runtime.ExceptionServices.ExceptionDispatchInfo.Throw(thrown);  // the caller's own error, as it was thrown
        }
        return new TurnResult(null, reader.End());
    }

    /// <summary>The request as it goes out: to this machine, on a core route, with the two headers a
    /// request has and nothing more. Anything else is refused here, before a connection is made.</summary>
    private HttpRequestMessage Message(Request request)
    {
        if (!CoreRoutes.Allows(request.Method, request.Path))
        {
            throw new LinkException(LinkFault.Refused, "That is not a route of the contract's core list, so it was not sent.");
        }
        if (!Uri.TryCreate($"http://127.0.0.1:{port}{request.Path}", UriKind.Absolute, out var address)
            || address is not { Scheme: "http", Host: "127.0.0.1", UserInfo: "", Fragment: "" } || address.Port != port || address.PathAndQuery != request.Path)
        {
            throw new LinkException(LinkFault.Refused, "The request's path would not go to this machine's server as written, so it was not sent.");
        }
        if (request.Headers.Keys.Any(name => name is not ("Authorization" or "Content-Type"))
            || !request.Headers.TryGetValue("Authorization", out var bearer) || !bearer.StartsWith("Bearer ", StringComparison.Ordinal)
            || bearer.Any(letter => letter is < ' ' or > '~'))
        {
            throw new LinkException(LinkFault.Refused, "A request carries the token in its Authorization header, and a content type where it has a body: nothing else.");
        }
        var message = new HttpRequestMessage(new HttpMethod(request.Method), address) { Version = HttpVersion.Version11, VersionPolicy = HttpVersionPolicy.RequestVersionExact };
        try
        {
            message.Headers.TryAddWithoutValidation("Authorization", bearer);
            message.Headers.ConnectionClose = true;
            if (request.Body is { } body)
            {
                var bytes = Text.GetBytes(body);
                if (bytes.Length > LongestRequest || request.Headers.GetValueOrDefault("Content-Type") != "application/json")
                {
                    throw new LinkException(LinkFault.Refused, "A body is JSON and only so long, so it was not sent.");
                }
                message.Content = new ByteArrayContent(bytes);
                message.Content.Headers.TryAddWithoutValidation("Content-Type", "application/json");
            }
            else if (request.Headers.ContainsKey("Content-Type") || request.Method is "POST" or "PUT")
            {
                throw new LinkException(LinkFault.Refused, "A request with no body names no content type, and a POST or a PUT has a body, so it was not sent.");
            }
            else
            {
                message.Content = new ByteArrayContent([]);  // nothing to send, and never "no body": see the class's fourth rule
            }
            return message;
        }
        catch
        {
            message.Dispose();
            throw;
        }
    }

    /// <summary>The whole body as text, or an error where it is longer than an answer may be or is not text.</summary>
    private static async Task<string> Read(HttpResponseMessage response, CancellationToken cancel)
    {
        await using var stream = await response.Content.ReadAsStreamAsync(cancel);
        using var kept = new MemoryStream();
        var buffer = new byte[16 * 1024];
        while (await stream.ReadAsync(buffer, cancel) is > 0 and var count)
        {
            if (kept.Length + count > LongestAnswer)
            {
                throw new LinkException(LinkFault.Unreadable, "The server's answer was longer than an answer may be.");
            }
            kept.Write(buffer, 0, count);
        }
        try
        {
            return Text.GetString(kept.GetBuffer(), 0, (int)kept.Length);
        }
        catch (DecoderFallbackException)
        {
            throw new LinkException(LinkFault.Unreadable, "The server's answer was not text.");
        }
    }

    /// <summary>A link that was disposed of sends nothing more, and says so in its own way: a store
    /// that asks one last question as the app closes gets a <see cref="LinkException"/>, as for any
    /// request that got no answer, and not an error of .NET's (code review, 2026-12-26).</summary>
    private void StillOpen()
    {
        if (gone.IsCancellationRequested)
        {
            throw Closed();
        }
    }

    private bool Left(Exception fault) => fault is ObjectDisposedException || (fault is OperationCanceledException && gone.IsCancellationRequested);

    private static LinkException Closed() => new(LinkFault.Closed, "The app is closing, so the request was given up.");

    /// <summary>The app is going away: every request this link has open ends now, a turn's stream
    /// included, and nothing more can be sent.</summary>
    public void Dispose()
    {
        gone.Cancel();
        http.Dispose();
    }
}
