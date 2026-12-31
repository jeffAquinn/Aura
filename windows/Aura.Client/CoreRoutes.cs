namespace Aura.Client;

/// <summary>The routes the link may call: the contract's core list (`[core]` in contract/v1/core.toml),
/// written out here and held to that file by a test. A route the first release doesn't use, or one
/// the server has and the contract doesn't list, is not called from Windows at all (Aura's review,
/// 2026-12-26).</summary>
public static class CoreRoutes
{
    public static readonly IReadOnlyList<string> All =
    [
        "GET /v1/status", "POST /v1/chat", "POST /v1/approvals", "GET /v1/approvals/pending", "POST /v1/stop", "GET /v1/health",
        "POST /v1/chat/capacity", "GET /v1/conversation", "POST /v1/conversation/new", "GET /v1/chats", "GET /v1/chats/{chat_id}/messages",
        "POST /v1/chats/open", "POST /v1/chats/archive", "POST /v1/chats/delete", "GET /v1/web/sites",
        "POST /v1/web/sites/requests/{request_id}", "DELETE /v1/web/sites/{host}", "GET /v1/web/searches",
        "POST /v1/web/searches/requests/{request_id}", "GET /v1/messages",
        "PUT /v1/connections/{connection_id}/chat", "GET /v1/changes", "GET /v1/changes/{change_id}", "POST /v1/changes/{change_id}/flag",
        "POST /v1/changes/{change_id}/undo", "POST /v1/changes/{change_id}/edit", "GET /v1/permissions", "PUT /v1/permissions",
        "GET /v1/connections", "GET /v1/connections/{connection_id}", "POST /v1/connections/{connection_id}/check",
        "POST /v1/connections/{connection_id}/connect", "POST /v1/connections/{connection_id}/disconnect", "GET /v1/mcp", "POST /v1/mcp",
        "DELETE /v1/mcp/{server_id}", "POST /v1/mcp/{server_id}/decide", "GET /v1/models", "PUT /v1/models", "POST /v1/models/sync-cloud",
        "PUT /v1/models/coding-engine", "POST /v1/models/unload", "GET /v1/developer", "PUT /v1/developer/{engine}/model",
        "POST /v1/developer/{engine}/check", "GET /v1/persona", "POST /v1/persona/reset",
        "GET /v1/hol", "POST /v1/hol/{name}/start", "GET /v1/hol/terminals/{terminal_id}", "POST /v1/hol/terminals/{terminal_id}/command",
        "POST /v1/hol/terminals/{terminal_id}/message", "POST /v1/hol/terminals/{terminal_id}/stop",
    ];

    /// <summary>The routes that take a query, and the only names each takes there. Every value is a number.</summary>
    private static readonly IReadOnlyDictionary<string, string[]> Queried = new Dictionary<string, string[]>
    {
        ["GET /v1/messages"] = ["after", "wait"],
        ["GET /v1/hol/terminals/{terminal_id}"] = ["after"],
    };

    /// <summary>Whether this method and path are a core route as written. A part in braces stands for
    /// one part of the path, of letters, digits, `.`, `_` and `-`, that is neither `.` nor `..`.
    /// Nothing is decoded: a path with a `%`, a backslash, an empty part or any other character is
    /// no route.</summary>
    public static bool Allows(string method, string path) => Route(method, path) is not null;

    /// <summary>The routes whose answer may take longer than an ordinary one, and how long each may
    /// take. The server does real work before it answers these, and says how long that can be: an
    /// account check runs one answer through a Developer's container (ninety seconds there), and the
    /// first one on a machine builds the container's images before that (up to twenty minutes each
    /// for the two). The server refuses a second check while one runs, so giving up early would
    /// leave the person with "busy" and no result (code review, 2026-12-30).</summary>
    private static readonly IReadOnlyDictionary<string, TimeSpan> Slow = new Dictionary<string, TimeSpan>
    {
        ["POST /v1/developer/{engine}/check"] = TimeSpan.FromMinutes(45),
        // A start with Create builds the same images when they are missing.
        ["POST /v1/hol/{name}/start"] = TimeSpan.FromMinutes(45),
        // Create's reply doesn't stream: the answer comes when its turn ends, and the server lets a turn run four hours.
        ["POST /v1/hol/terminals/{terminal_id}/message"] = TimeSpan.FromMinutes(245),
    };

    /// <summary>How long this request's answer may take where that is longer than an ordinary one's, or nothing.</summary>
    public static TimeSpan? Longer(string method, string path) => Route(method, path) is { } route && Slow.TryGetValue(route, out var limit) ? limit : null;

    /// <summary>The core route this method and path are, as the list writes it, or nothing.</summary>
    private static string? Route(string method, string path)
    {
        if (string.IsNullOrEmpty(method) || string.IsNullOrEmpty(path) || path[0] != '/')
        {
            return null;
        }
        var (plain, query) = path.IndexOf('?') is >= 0 and var at ? (path[..at], path[(at + 1)..]) : (path, null);
        var parts = plain.Split('/');
        foreach (var route in All)
        {
            var (verb, written) = (route[..route.IndexOf(' ')], route[(route.IndexOf(' ') + 1)..]);
            var shape = written.Split('/');
            if (verb != method || shape.Length != parts.Length)
            {
                continue;
            }
            if (shape.Zip(parts).All(pair => pair.First.StartsWith('{') ? Names(pair.Second) : pair.First == pair.Second))
            {
                return query is null || (Queried.TryGetValue(route, out var names) && Asks(query, names)) ? route : null;
            }
        }
        return null;
    }

    private static bool Names(string part) =>
        part is { Length: >= 1 and <= 253 } and not ("." or "..") && part.All(letter => char.IsAsciiLetterOrDigit(letter) || letter is '.' or '_' or '-');

    private static bool Asks(string query, string[] names) =>
        query.Split('&').All(pair => pair.Split('=') is [var name, { Length: >= 1 and <= 10 } number] && names.Contains(name) && number.All(char.IsAsciiDigit));
}
