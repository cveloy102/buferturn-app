#if BUFERTURN_ISOLATED_QA
namespace BuferTurn;

internal sealed partial class Popup
{
    // This explicit mode is for the owner, never the automated tests. Normal RC data
    // and registry stay separate. The owner decides what to paste and which group to join.
    internal static int RunOwnerQa(bool hidden, bool linked = false)
    {
        try
        {
            var suffix = linked ? "LinkedSynthesis" : "Manual";
            using var wake = new EventWaitHandle(false, EventResetMode.AutoReset, @"Local\BuferTURN.OwnerQa." + suffix, out bool first);
            if (!first) { wake.Set(); return 0; }
            var folder = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
                linked ? "BuferTURN-QA-SyntheticGroup" : "BuferTURN-QA-OneFeed");
            if (linked && !File.Exists(Path.Combine(folder, "history.dpapi")))
            {
                MessageBox.Show("Этот профиль ещё не привязан к синтетическому стенду.", "BuferTURN QA");
                return 4;
            }
            using var ui = new Popup(new Vault(folder), NativeClipboard.Read, NativeClipboard.Write,
                pair => new Relay(pair), new StartupRegistration(null, () => null, _ => { }));
            ui.Text = linked ? "BuferTURN QA — синтетический стенд" : "BuferTURN QA — ручной тест";
            using var context = new TrayContext(ui, wake, startHidden: hidden, linked ? "BuferTURN QA · синтетический стенд" : "BuferTURN QA · ручной тест");
            Application.Run(context);
            return 0;
        }
        catch (Exception)
        {
            MessageBox.Show("Не удалось открыть отдельный профиль BuferTURN QA.",
                "BuferTURN QA", MessageBoxButtons.OK, MessageBoxIcon.Error);
            return 1;
        }
    }
}
#endif
