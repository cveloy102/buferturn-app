using Microsoft.Win32;

namespace BuferTurn;

// No service, scheduled task or machine-wide registration. Nothing is written
// unless the user presses the explicit switch in Settings.
internal sealed class StartupRegistration(string? executable, Func<object?> read, Action<string?> write)
{
    internal enum State { Off, On, Other, Unavailable }
    const string KeyName = @"Software\Microsoft\Windows\CurrentVersion\Run";
    const string ValueName = "BuferTURN";

    public static StartupRegistration ForCurrentUser() => new(Environment.ProcessPath, () =>
    {
        using var key = Registry.CurrentUser.OpenSubKey(KeyName);
        return key?.GetValue(ValueName, null, RegistryValueOptions.DoNotExpandEnvironmentNames);
    }, value =>
    {
        using var key = Registry.CurrentUser.CreateSubKey(KeyName);
        if (value == null) key.DeleteValue(ValueName, throwOnMissingValue: false);
        else key.SetValue(ValueName, value, RegistryValueKind.String);
    });

    string Command => $"\"{executable}\" --tray";

    public State Inspect()
    {
        if (string.IsNullOrEmpty(executable) || !Path.IsPathFullyQualified(executable)
            || !string.Equals(Path.GetFileName(executable), "BuferTURN.exe", StringComparison.OrdinalIgnoreCase)
            || executable.IndexOfAny(['"', '\r', '\n']) >= 0 || Command.Length > 260)
            return State.Unavailable;
        try
        {
            return read() switch
            {
                null => State.Off,
                string value when string.Equals(value, Command, StringComparison.OrdinalIgnoreCase) => State.On,
                _ => State.Other
            };
        }
        catch (Exception ex) when (ex is IOException or UnauthorizedAccessException or System.Security.SecurityException)
        {
            return State.Unavailable;
        }
    }

    public State Toggle()
    {
        var current = Inspect();
        // A moved install or another program may own the name. Never overwrite it.
        if (current is State.On or State.Off)
        {
            write(current == State.On ? null : Command);
            var result = Inspect();
            if (result == current) throw new IOException();
            return result;
        }
        return current;
    }
}
