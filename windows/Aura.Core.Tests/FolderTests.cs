namespace Aura.Core.Tests;

/// <summary>The folder, and that these tests know all of it (phase W2, T1).</summary>
[TestClass]
public sealed class FolderTests
{
    /// <summary>Every example in contract/v1/, by name. An example that is added to the folder fails
    /// here until it is named, and then in the tests that read answers, streams and refusals until
    /// the library reads it or a reason says why not.</summary>
    public static readonly string[] Named =
    [
        "approval-allowed", "approval-card", "approval-denied", "approval-no-id", "approval-none-waiting", "approval-not-started",
        "approval-stale", "approval-stopped-said", "approval-waiting", "approval-wrong-count",
        "change-edit", "change-edit-stale", "change-flag", "change-one", "change-undo", "change-undo-newer", "change-unknown", "changes-list",
        "chat-archive", "chat-capacity", "chat-delete", "chat-delete-unknown", "chat-failed", "chat-line-ends", "chat-messages", "chat-messages-unknown",
        "chat-open", "chat-open-unknown", "chat-stopped-said", "chat-stopped", "chat-turn", "chats-list",
        "connection-chat-not-ready", "connection-chat-refused", "connection-check-refused", "connection-connect-refused", "connection-disconnect", "connection-one", "connection-unknown",
        "connections-list", "conversation", "conversation-new",
        "custom-server-add", "custom-server-add-refused", "custom-server-approved", "custom-server-removed", "custom-server-unknown",
        "custom-servers-none", "custom-servers-one", "custom-servers-review",
        "coding-engine-change", "developer-check-not-signed-in", "developer-check-unknown", "developer-model",
        "developer-model-refused", "developer-unknown", "developers-list", "models-unload", "persona", "persona-reset",
        "hol-list", "hol-start", "hol-start-stale", "hol-terminal", "hol-terminal-unknown", "hol-command", "hol-message", "hol-stop",
        "hol-message-stopped",
        "error-busy", "error-invalid-body", "error-no-token", "error-not-json", "error-wrong-host", "health",
        "messages-none", "messages-one", "models-change", "models-change-refused", "models-list", "models-sync-refused",
        "permissions-change", "permissions-floor-refused", "permissions-list", "plan-card", "plan-step-card",
        "search-allowed", "search-denied", "search-request-gone", "search-waiting", "searches-none",
        "site-removed", "site-request-gone", "sites-none", "sites-one", "status", "stop-nothing-running", "stop-running",
    ];

    [TestMethod]
    public void TheFolderHoldsExactlyTheExamplesNamedHere()
    {
        var (named, held) = (Named.Order(StringComparer.Ordinal).ToArray(), Contract.Examples.Select(example => example.Name).Order(StringComparer.Ordinal).ToArray());
        CollectionAssert.AreEqual(named, held,
            $"in the folder and not named here: [{string.Join(", ", held.Except(named))}]; named here and not in the folder: [{string.Join(", ", named.Except(held))}]");
    }

    [TestMethod]
    public void EveryExampleBelongsToACoreRouteAndEveryCoreRouteHasItsExamples()
    {
        var listed = Contract.CoreRoutes.Values.SelectMany(names => names).Order(StringComparer.Ordinal).ToArray();
        CollectionAssert.AreEqual(Named.Order(StringComparer.Ordinal).ToArray(), listed, "core.toml and the folder name the same examples");
        Assert.IsTrue(Contract.CoreRoutes.Count >= 38 && Contract.CoreRoutes.Values.All(names => names.Length > 0));
        foreach (var (route, names) in Contract.CoreRoutes)
        {
            foreach (var example in names.Select(Contract.Named))
            {
                Assert.IsTrue(Matches(route, example.Method, example.Path), $"{example.Name} is listed under {route} and asks {example.Method} {example.Path}");
            }
        }
    }

    /// <summary>Whether a request is one to this route: the method, and the path with any word where
    /// the route has a name in braces.</summary>
    private static bool Matches(string route, string method, string path)
    {
        var (verb, pattern) = (route.Split(' ')[0], route.Split(' ')[1].Split('/'));
        var parts = path.Split('/');
        return verb == method && pattern.Length == parts.Length
            && pattern.Zip(parts).All(pair => pair.First == pair.Second || (pair.First.StartsWith('{') && pair.Second.Length > 0));
    }
}
