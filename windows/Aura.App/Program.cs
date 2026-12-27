using System.Windows;

namespace Aura.Desktop;

public static class Program
{
    /// <summary>One app for each person signed in. A second one would start a second server over the
    /// same folders, and the two would each take the other's conversation for their own.</summary>
    private const string OnlyOne = @"Local\Aura.Desktop.OnlyOne";

    [STAThread]
    public static void Main()
    {
        using var only = new Mutex(initiallyOwned: true, OnlyOne, out var first);
        if (!first)
        {
            MessageBox.Show("Aura is already open.", "Aura", MessageBoxButton.OK, MessageBoxImage.Information);
            return;
        }
        var app = new Application { ShutdownMode = ShutdownMode.OnMainWindowClose };
#pragma warning disable WPF0001  // the Windows 11 look, light or dark as Windows is set: .NET still marks it as new
        app.ThemeMode = ThemeMode.System;
#pragma warning restore WPF0001
        app.DispatcherUnhandledException += (_, fault) =>
        {
            // The app goes on: a window that failed to draw something is no reason to drop the server and
            // the turn it runs. The link's and the stores' errors never hold the token or a body.
            MessageBox.Show($"Something went wrong in the app ({fault.Exception.GetType().Name}): {fault.Exception.Message}", "Aura", MessageBoxButton.OK, MessageBoxImage.Warning);
            fault.Handled = true;
        };
        app.Run(new MainWindow());
    }
}
