using System.ComponentModel;
using System.Diagnostics;
using System.Security.Cryptography;
using System.Text;
using Aura.Core;

namespace Aura.Client;

/// <summary>The server didn't start. The message is one of this class's own sentences, and
/// <see cref="Said"/> holds the last lines the server wrote to its error stream as it stopped,
/// to show the person. Neither ever holds the token.</summary>
public sealed class ServerStartException(string why, string said) : Exception(why)
{
    public string Said { get; } = said;
}

/// <summary>The command that starts the server: a program and its arguments, as one line.</summary>
public sealed record ServerCommand(string Program, string Arguments)
{
    /// <summary>The script that starts the server for a proof on the PC: scratch folders and keys
    /// kept in the server's memory, gone when it stops (docs/windows-pc-setup.md).</summary>
    public const string ScratchScript = "~/Aura/scripts/pc-server-scratch.sh";

    /// <summary>The script the app starts the server with: scratch folders still, and the app's own
    /// store for keys, which the server asks for on the app's pipe (the design's section 5).</summary>
    public const string KeysScript = "~/Aura/scripts/pc-server-keys.sh";

    /// <summary>The server inside a WSL2 distro: `wsl.exe -d distro -- bash -lc "script"`, the
    /// command the PC's proofs were made with. With no distro named, WSL's default one. Both names
    /// are held to a few plain characters, so neither can add an argument or a second command.</summary>
    public static ServerCommand InWsl(string? distro, string script)
    {
        if (distro is not null && (distro.Length is < 1 or > 64 || !distro.All(letter => char.IsAsciiLetterOrDigit(letter) || letter is '.' or '_' or '-') || distro[0] == '-'))
        {
            throw new ArgumentException("A distro's name is letters, digits, ., _ and -.", nameof(distro));
        }
        if (script.Length is < 1 or > 260 || !script.All(letter => char.IsAsciiLetterOrDigit(letter) || letter is '.' or '_' or '-' or '/' or '~') || script[0] == '-')
        {
            throw new ArgumentException("The server's script is named by its path in the distro: letters, digits, ., _, -, / and ~.", nameof(script));
        }
        return new ServerCommand(Wsl, (distro is null ? "" : $"-d {distro} ") + $"-- bash -lc \"{script}\"");
    }

    /// <summary>WSL's own program, by its full path in the system folder. A bare name would be looked
    /// for in the app's folder and the current one first, where another program could have left a
    /// file of that name to be handed the token.</summary>
    public static string Wsl => Path.Combine(Environment.SystemDirectory, "wsl.exe");
}

/// <summary>The line the server writes once it listens: `AURA_READY port=N`.</summary>
public static class ReadyLine
{
    /// <summary>The port the line names, or none where the line is anything else.</summary>
    public static int? Port(string line)
    {
        const string start = "AURA_READY port=";
        var said = line.TrimEnd('\r');
        if (!said.StartsWith(start, StringComparison.Ordinal))
        {
            return null;
        }
        var number = said[start.Length..];
        return number.Length is >= 1 and <= 5 && number.All(char.IsAsciiDigit) && int.Parse(number) is >= 1 and <= 65535 and var port ? port : null;
    }
}

/// <summary>The server as the app runs it (the start-up exchange proved on the PC, 2026-12-26;
/// proofs/a583f9f/by-hand.md, steps 3 and 4). The app makes a token for this run alone and writes it
/// as the first line of the server's standard input; the server answers `AURA_READY port=N` on its
/// standard output; and the pipe is then held open for as long as the server should run. The
/// server stops when the pipe closes, so it stops when this is disposed of and when the app
/// crashes: no copy is left holding the port.
///
/// The token is never handed out. It leaves this class once, on that pipe, and otherwise only
/// inside the requests <see cref="Asks"/> builds. It is not put in the environment or on a command
/// line, where another program could read it.</summary>
public sealed class ServerHost : IDisposable
{
    /// <summary>How long a start may take. The first start on a machine also fetches the server's
    /// packages, which is why it is minutes.</summary>
    public static readonly TimeSpan StartLimit = TimeSpan.FromMinutes(5);

    private static readonly UTF8Encoding Plain = new(encoderShouldEmitUTF8Identifier: false);
    private readonly Process process;
    private readonly Lock gate = new();
    private readonly Queue<string> said = new();  // the last lines of the server's error stream
    private readonly Lock pipe = new();  // one writer at a time on the way down
    private ISecretStore? keys;
    private bool leaving;

    private ServerHost(Process process) => this.process = process;

    /// <summary>The port the server listens on, on this machine's loopback.</summary>
    public int Port { get; private set; }

    /// <summary>The builder of this run's requests: it carries the token.</summary>
    public Requests Asks { get; private set; } = null!;

    /// <summary>The server stopped by itself: it failed, or something else ended it. Not raised when
    /// the app itself let it go. It may come from any thread.</summary>
    public event Action? Stopped;

    /// <summary>The server stopped by itself. A caller that listens to <see cref="Stopped"/> looks
    /// here once it does: the server may have gone before anyone was listening.</summary>
    public bool HasStopped { get; private set; }

    /// <summary>Once it was let go: it stopped when its pipe closed, and didn't have to be ended.</summary>
    public bool StoppedWithItsPipe { get; private set; }

    /// <summary>The last lines the server wrote to its error stream.</summary>
    public string Said
    {
        get
        {
            lock (gate)
            {
                return string.Join('\n', said);
            }
        }
    }

    /// <summary>Start the server and wait until it says it is ready. With `keys`, the app's store
    /// of Aura's secrets, what the server asks for on the pipe is answered from it, before the
    /// ready line and for as long as the server runs; with none, an ask gets no answer and the
    /// server goes without (a scratch run keeps its keys in its own memory and never asks).</summary>
    public static async Task<ServerHost> Start(ServerCommand command, TimeSpan? limit = null, CancellationToken cancel = default, ISecretStore? keys = null)
    {
        var process = new Process
        {
            StartInfo = new ProcessStartInfo(command.Program, command.Arguments)
            {
                UseShellExecute = false,
                CreateNoWindow = true,
                RedirectStandardInput = true,
                RedirectStandardOutput = true,
                RedirectStandardError = true,
                StandardInputEncoding = Plain,  // no byte-order mark before the token
                StandardOutputEncoding = Plain,
                StandardErrorEncoding = Plain,
                // WSL's own messages (no such distro, WSL not installed) are UTF-16 unless it is told otherwise.
                Environment = { ["WSL_UTF8"] = "1" },
            },
            EnableRaisingEvents = true,
        };
        try
        {
            process.Start();
        }
        catch (Exception fault) when (fault is Win32Exception or InvalidOperationException or PlatformNotSupportedException)
        {
            process.Dispose();
            throw new ServerStartException($"{command.Program} couldn't be started. Is WSL installed?", "");
        }
        var host = new ServerHost(process) { keys = keys };
        try
        {
            _ = host.KeepWhatItSays();
            var token = Convert.ToHexStringLower(RandomNumberGenerator.GetBytes(32));
            process.StandardInput.NewLine = "\n";
            try
            {
                await process.StandardInput.WriteLineAsync(token.AsMemory(), cancel);
                await process.StandardInput.FlushAsync(cancel);  // and the pipe stays open: closing it is how the server is stopped
            }
            catch (IOException)
            {
                // It went before it could be told the token: the pipe has nobody at its other end.
                await Task.Delay(200, CancellationToken.None);  // let its last words arrive
                throw new ServerStartException("The server stopped before it was ready.", host.Said);
            }

            using var waited = CancellationTokenSource.CreateLinkedTokenSource(cancel);
            waited.CancelAfter(limit ?? StartLimit);
            while (true)
            {
                string? line;
                try
                {
                    line = await process.StandardOutput.ReadLineAsync(waited.Token);
                }
                catch (OperationCanceledException) when (!cancel.IsCancellationRequested)
                {
                    throw new ServerStartException("The server didn't say it was ready in time.", host.Said);
                }
                if (line is null)
                {
                    await Task.Delay(200, CancellationToken.None);  // let its last words arrive
                    throw new ServerStartException("The server stopped before it was ready.", host.Said);
                }
                if (ReadyLine.Port(line) is { } port)
                {
                    host.Port = port;
                    host.Asks = new Requests(token);
                    break;
                }
                host.Serve(line);
                if (!line.StartsWith("AURA_FRAME", StringComparison.Ordinal))
                {
                    host.Keep(line);  // what WSL or the script said in place of starting; never a frame, which may carry a key
                }
            }
            _ = host.Drain();
            process.Exited += (_, _) => host.Ended();
            if (process.HasExited)
            {
                throw new ServerStartException("The server stopped as soon as it was ready.", host.Said);
            }
            return host;
        }
        catch
        {
            host.Dispose();
            throw;
        }
    }

    /// <summary>Answer a line that asks for one of Aura's secrets, from the app's store. Any other
    /// line is let go. The answer carries the secret, so it goes down the pipe and nowhere else:
    /// it is not kept, logged or shown.</summary>
    private void Serve(string line)
    {
        if (keys is null || SecretDesk.Answer(line, keys) is not { } answer)
        {
            return;
        }
        try
        {
            lock (pipe)
            {
                process.StandardInput.WriteLine(answer);
                process.StandardInput.Flush();
            }
        }
        catch (Exception fault) when (fault is IOException or ObjectDisposedException or InvalidOperationException)
        {
            // The server has gone, or is being let go: there is nobody to answer.
        }
    }

    /// <summary>What the server writes after its ready line: an ask is answered, and the rest is read
    /// and let go, so its pipe never fills.</summary>
    private async Task Drain()
    {
        try
        {
            while (await process.StandardOutput.ReadLineAsync() is { } line)
            {
                Serve(line);
            }
        }
        catch (Exception fault) when (fault is IOException or ObjectDisposedException or InvalidOperationException)
        {
        }
    }

    private async Task KeepWhatItSays()
    {
        try
        {
            while (await process.StandardError.ReadLineAsync() is { } line)
            {
                Keep(line);
            }
        }
        catch (Exception fault) when (fault is IOException or ObjectDisposedException or InvalidOperationException)
        {
        }
    }

    private void Keep(string line)
    {
        lock (gate)
        {
            said.Enqueue(line.Length > 500 ? line[..500] : line);
            while (said.Count > 12)
            {
                said.Dequeue();
            }
        }
    }

    private void Ended()
    {
        lock (gate)
        {
            if (leaving)
            {
                return;
            }
            HasStopped = true;
        }
        Stopped?.Invoke();
    }

    /// <summary>Let the server go: its pipe is closed, which is its word to stop, and it is given a
    /// few seconds to do so. One that hasn't by then is ended, with whatever it started.</summary>
    public void Dispose()
    {
        lock (gate)
        {
            if (leaving)
            {
                return;
            }
            leaving = true;
        }
        try
        {
            lock (pipe)
            {
                process.StandardInput.Close();
            }
        }
        catch (Exception fault) when (fault is IOException or ObjectDisposedException or InvalidOperationException)
        {
        }
        try
        {
            StoppedWithItsPipe = process.WaitForExit(TimeSpan.FromSeconds(8));
            if (!StoppedWithItsPipe)
            {
                process.Kill(entireProcessTree: true);
                process.WaitForExit(TimeSpan.FromSeconds(4));
            }
        }
        catch (Exception fault) when (fault is InvalidOperationException or Win32Exception or NotSupportedException or AggregateException)
        {
            // It had gone already, or part of what it started couldn't be ended: there is nothing more to do here.
        }
        finally
        {
            process.Dispose();
        }
    }
}
