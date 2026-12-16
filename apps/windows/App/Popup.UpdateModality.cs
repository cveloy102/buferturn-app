namespace BuferTurn;

internal sealed partial class Popup
{
    UpdateDialog? activeUpdateDialog;

    bool FocusOwnedUpdate()
    {
        if (activeUpdateDialog is not { IsDisposed: false } dialog) return false;
        // Only called in response to opening the app (including a tray click).
        // The modal remains a normal window, not a system-wide topmost one.
        if (dialog.Visible) dialog.Activate();
        return true;
    }

    internal void ToggleFromTray(Point at)
    {
        if (FocusOwnedUpdate()) return;
        if (Visible) Hide();
        else Open(at: at);
    }

    DialogResult ShowOwnedUpdateDialog(UpdateDialog dialog)
    {
        if (FocusOwnedUpdate()) return DialogResult.None;
        activeUpdateDialog = dialog;
        bool restoreTopmost = TopMost;
        var previousFocus = ActiveControl;
        try
        {
            // Keeping the owner in the topmost band let explicit tray activation
            // put it above an update dialog. Both windows use normal z-order for
            // this modal; ShowDialog gives the child a real owner and disables it.
            TopMost = false;
            dialog.TopMost = false;
            return WithOverlay(() => dialog.ShowDialog(this));
        }
        finally
        {
            activeUpdateDialog = null;
            if (!IsDisposed && !Disposing)
            {
                bool ownerHasFocus = ActiveForm == this || ContainsFocus;
                // Do not raise our former owner over a different application
                // when the dialog was dismissed after the user switched away.
                if (Visible && !ownerHasFocus) Hide();
                TopMost = restoreTopmost;
                if (Visible && ownerHasFocus)
                {
                    ReanchorPage();
                    if (previousFocus is { IsDisposed: false, CanFocus: true })
                        previousFocus.Focus();
                }
            }
        }
    }
}
