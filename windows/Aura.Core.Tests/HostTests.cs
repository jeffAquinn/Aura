using Aura.Client;

namespace Aura.Core.Tests;

/// <summary>How the app starts its server and lets it go (the start-up exchange proved on the PC,
/// 2026-12-26). The server here is a stand-in: a shell that reads one line, says it is ready and
/// then reads until its input closes, which is all the exchange is.</summary>
[TestClass]
public sealed class HostTests
{
    [TestMethod]
    public void TheReadyLineIsReadExactlyAndNothingElseIsAPort()
    {
        Assert.AreEqual(8123, ReadyLine.Port("AURA_READY port=8123"));
        Assert.AreEqual(8123, ReadyLine.Port("AURA_READY port=8123\r"));
        Assert.AreEqual(65535, ReadyLine.Port("AURA_READY port=65535"));
        foreach (var other in new[] { "", "AURA_READY", "AURA_READY port=", "AURA_READY port=0", "AURA_READY port=65536", "AURA_READY port=123456",
                                      "AURA_READY port=81 23", "AURA_READY port=-1", "AURA_READY port=8123 ", " AURA_READY port=8123",
                                      "aura_ready port=8123", "listening on 127.0.0.1:8123", "AURA_READY port=8123x" })
        {
            Assert.IsNull(ReadyLine.Port(other), other);
        }
    }

    [TestMethod]
    public void TheCommandInWslIsTheProvedOneAndTakesNoOtherArgument()
    {
        // WSL's own program by its full path: a bare name is looked for in the app's folder first.
        var wsl = Path.Combine(Environment.SystemDirectory, "wsl.exe");
        Assert.AreEqual(wsl, ServerCommand.Wsl);
        Assert.IsTrue(!OperatingSystem.IsWindows() || Path.IsPathFullyQualified(wsl), wsl);
        Assert.AreEqual(new ServerCommand(wsl, "-d Ubuntu -- bash -lc \"~/Aura/scripts/pc-server-scratch.sh\""), ServerCommand.InWsl("Ubuntu", ServerCommand.ScratchScript));
        Assert.AreEqual(new ServerCommand(wsl, "-- bash -lc \"~/Aura/scripts/pc-server-scratch.sh\""), ServerCommand.InWsl(null, ServerCommand.ScratchScript));
        foreach (var distro in new[] { "", "Ubuntu --user root", "-u", "a\"b", "a;b", "a b", new string('a', 65) })
        {
            Assert.ThrowsExactly<ArgumentException>(() => ServerCommand.InWsl(distro, ServerCommand.ScratchScript), distro);
        }
        foreach (var script in new[] { "", "a b", "a;b", "a\"b", "$(id)", "a&&b", "a|b", "`id`", "-c", "a\\b", "a'b", "a\nb" })
        {
            Assert.ThrowsExactly<ArgumentException>(() => ServerCommand.InWsl("Ubuntu", script), script);
        }
    }

    /// <summary>A stand-in for the server, for this machine's own shell. It takes the token's line,
    /// answers with what it was told to say, and then reads until its input closes.</summary>
    private static ServerCommand StandIn(string says) => OperatingSystem.IsWindows()
        ? new ServerCommand("powershell.exe", $"-NoProfile -NonInteractive -Command \"$t = [Console]::In.ReadLine(); if ($t.Length -ne 64) {{ exit 3 }}; [Console]::Out.WriteLine('starting'); [Console]::Out.WriteLine('{says}'); [Console]::In.ReadToEnd() | Out-Null\"")
        : new ServerCommand("/bin/sh", $"-c \"read t; [ ${{#t}} -eq 64 ] || exit 3; echo starting; echo '{says}'; cat > /dev/null\"");

    [TestMethod]
    [Timeout(120_000)]
    public async Task TheServerIsStartedWithItsTokenOnTheFirstLineAndStopsWhenItIsLetGo()
    {
        var host = await ServerHost.Start(StandIn("AURA_READY port=4242"), TimeSpan.FromSeconds(90));
        var stopped = false;
        host.Stopped += () => stopped = true;
        Assert.AreEqual(4242, host.Port);
        // The token is in the requests and nowhere the host shows: 64 hexadecimal digits, made for this run.
        var bearer = host.Asks.Get("/v1/status").Headers["Authorization"];
        Assert.IsTrue(bearer.StartsWith("Bearer ", StringComparison.Ordinal) && bearer.Length == 71 && bearer[7..].All(char.IsAsciiHexDigitLower), "a token of 64 hexadecimal digits");
        await Task.Delay(1500);
        Assert.IsFalse(stopped, "the stand-in runs for as long as the pipe is held");
        host.Dispose();
        host.Dispose();  // twice is once
        Assert.IsFalse(stopped, "letting the server go is not the server stopping by itself");
        Assert.IsTrue(host.StoppedWithItsPipe, "it stopped because its pipe closed, and didn't have to be ended");

        var again = await ServerHost.Start(StandIn("AURA_READY port=4243"), TimeSpan.FromSeconds(90));
        Assert.AreNotEqual(bearer, again.Asks.Get("/v1/status").Headers["Authorization"], "each run has its own token");
        again.Dispose();
    }

    /// <summary>A stand-in that asks for a key before it says it is ready and sets one after, as the
    /// server does on the app's pipe, and writes each answer it got to its error stream. In the asks
    /// a `~` stands for a double quote, which a command line would lose.</summary>
    private static ServerCommand Asking(string first, string second)
    {
        (first, second) = (first.Replace('"', '~'), second.Replace('"', '~'));
        return OperatingSystem.IsWindows()
            ? new ServerCommand("powershell.exe", "-NoProfile -NonInteractive -Command \"$q = [string][char]34; $t = [Console]::In.ReadLine(); "
                + $"[Console]::Out.WriteLine('{first}'.Replace('~', $q)); $a = [Console]::In.ReadLine(); [Console]::Error.WriteLine('first ' + $a); "
                + $"[Console]::Out.WriteLine('AURA_READY port=4244'); [Console]::Out.WriteLine('{second}'.Replace('~', $q)); $b = [Console]::In.ReadLine(); "
                + "[Console]::Error.WriteLine('second ' + $b); [Console]::In.ReadToEnd() | Out-Null\"")
            : new ServerCommand("/bin/sh", $"-c \"read -r t; echo '{first}' | tr '~' '\\042'; read -r a; printf 'first %s\\n' \\\"$a\\\" >&2; echo 'AURA_READY port=4244'; "
                + $"echo '{second}' | tr '~' '\\042'; read -r b; printf 'second %s\\n' \\\"$b\\\" >&2; cat > /dev/null\"");
    }

    [TestMethod]
    [Timeout(120_000)]
    public async Task WhatTheServerAsksOnThePipeIsAnsweredFromTheAppsStoreBeforeItIsReadyAndAfter()
    {
        static string Ask(string op, string name, string? value) => Frames.Write(Frames.Ask, writer =>
        {
            writer.WriteString("op", op);
            writer.WriteString("name", name);
            if (value is not null)
            {
                writer.WriteString("value", value);
            }
            writer.WriteString("id", op + "0123456789");
        });
        var keys = new MemorySecrets();
        keys.Kept["anthropic_api_key"] = "example-value-not-a-key";
        using var host = await ServerHost.Start(Asking(Ask("get", "anthropic_api_key", null), Ask("set", "tavily_api_key", "another-example-value")), TimeSpan.FromSeconds(90), keys: keys);
        Assert.AreEqual(4244, host.Port);
        for (var waited = 0; waited < 100 && !host.Said.Contains("second ", StringComparison.Ordinal); waited++)
        {
            await Task.Delay(100);
        }
        var said = host.Said.Split('\n').Select(line => line.TrimEnd('\r')).ToArray();
        var first = Frames.Read(said.Single(line => line.StartsWith("first ", StringComparison.Ordinal))[6..]);
        var second = Frames.Read(said.Single(line => line.StartsWith("second ", StringComparison.Ordinal))[7..]);
        Assert.IsTrue(first is { Kind: Frames.Answer } && second is { Kind: Frames.Answer }, host.Said);
        Assert.AreEqual("get0123456789", first!.Payload.GetProperty("id").GetString());
        Assert.AreEqual("example-value-not-a-key", first.Payload.GetProperty("value").GetString());
        Assert.AreEqual("set0123456789", second!.Payload.GetProperty("id").GetString());
        Assert.IsTrue(second.Payload.GetProperty("ok").GetBoolean());
        Assert.AreEqual("another-example-value", keys.Kept["tavily_api_key"]);
        CollectionAssert.AreEqual(new[] { "get anthropic_api_key", "set tavily_api_key" }, keys.Asked);
        host.Dispose();
        Assert.IsTrue(host.StoppedWithItsPipe, "closing the pipe still stops it");
    }

    [TestMethod]
    [Timeout(120_000)]
    public async Task AServerThatStopsOrSaysNothingIsAFailureToStartAndNotAPort()
    {
        var ended = await Assert.ThrowsExactlyAsync<ServerStartException>(() => ServerHost.Start(
            OperatingSystem.IsWindows()
                ? new ServerCommand("powershell.exe", "-NoProfile -NonInteractive -Command \"[Console]::Error.WriteLine('no store for the keys'); exit 1\"")
                : new ServerCommand("/bin/sh", "-c \"echo 'no store for the keys' >&2; exit 1\""),
            TimeSpan.FromSeconds(90)));
        Assert.AreEqual("The server stopped before it was ready.", ended.Message);
        StringAssert.Contains(ended.Said, "no store for the keys");

        // One that is gone before the token can be written to it is the same failure, whichever of
        // the two notices it first: the write to a pipe nobody reads, or the end of its output.
        for (var time = 0; time < 5; time++)
        {
            var gone = await Assert.ThrowsExactlyAsync<ServerStartException>(() => ServerHost.Start(
                OperatingSystem.IsWindows() ? new ServerCommand("cmd.exe", "/c exit 1") : new ServerCommand("/bin/sh", "-c \"exit 1\""), TimeSpan.FromSeconds(90)));
            Assert.AreEqual("The server stopped before it was ready.", gone.Message);
        }

        var silent = await Assert.ThrowsExactlyAsync<ServerStartException>(() => ServerHost.Start(StandIn("not the line"), TimeSpan.FromSeconds(5)));
        Assert.AreEqual("The server didn't say it was ready in time.", silent.Message);

        var missing = await Assert.ThrowsExactlyAsync<ServerStartException>(() => ServerHost.Start(new ServerCommand("no-such-program-for-aura", ""), TimeSpan.FromSeconds(5)));
        StringAssert.Contains(missing.Message, "couldn't be started");
    }
}
