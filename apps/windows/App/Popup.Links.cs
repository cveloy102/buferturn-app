using System.ComponentModel;
using System.Diagnostics;

namespace BuferTurn;

internal sealed partial class Popup
{
    const string LinkActionName = "Открыть ссылку";

    void OpenSelectedLink()
    {
        if (SelectedCurrent() is not { Clip.Kind: ClipType.Text } entry || list.SelectedLinks.Count == 0) return;
        if (list.SelectedLinks.Count == 1)
        {
            LaunchLink(entry.Id, list.SelectedLinks[0]);
            return;
        }
        if (linkPicker.Visible) return;
        ReplaceChoices(linkPicker.Items, entry.Id, list.SelectedLinks);
        var row = list.GetItemRectangle(list.SelectedIndex);
        linkPicker.Show(list, new Point(Math.Max(0, row.Right - LogicalToDeviceUnits(103)),
            Math.Clamp(row.Bottom, 0, list.ClientSize.Height)));
        linkPicker.Items[0].Select();
    }

    void UpdateLinkMenu(Guid id)
    {
        var links = list.SelectedLinks;
        menuOpenLink.Visible = links.Count != 0;
        ReplaceChoices(menuOpenLink.DropDownItems, id, links.Count > 1 ? links : []);
    }

    void ReplaceChoices(ToolStripItemCollection choices, Guid id, IReadOnlyList<WebLink> links)
    {
        foreach (var old in choices.Cast<ToolStripItem>().ToArray()) old.Dispose();
        choices.Clear();
        for (int i = 0; i < links.Count; i++)
        {
            var link = links[i];
            string preview = link.Address.Length <= 72 ? link.Address : link.Address[..52] + "…" + link.Address[^19..];
            var item = new ToolStripMenuItem($"{i + 1}. {preview.Replace("&", "&&", StringComparison.Ordinal)}",
                null, (_, _) => LaunchLink(id, link))
            {
                AccessibleName = $"{LinkActionName}: {link.Address}",
                ForeColor = Theme.Ink
            };
            choices.Add(item);
        }
    }

    void LaunchLink(Guid id, WebLink link)
    {
        // A delayed menu choice must not open a link from an expired/replaced record.
        if (!Visible || SelectedCurrent()?.Id != id || !list.SelectedLinks.Contains(link)) return;
        try { openWebLink(link); }
        catch (Exception error) when (error is Win32Exception or InvalidOperationException or
            System.IO.IOException or UnauthorizedAccessException or System.Security.SecurityException)
        {
            // Never add the URI, exception message, or clipboard text to status/logs.
            Status("Не удалось открыть ссылку. Проверьте браузер по умолчанию.", true);
        }
    }

    static void LaunchDefaultBrowser(WebLink link)
    {
        // Link detection provides a strict absolute http(s) URI. Re-check scheme at
        // the OS boundary; never construct a command line or invoke a shell program.
        if (!link.Parsed.IsAbsoluteUri || link.Parsed.Scheme is not ("http" or "https")) return;
        using var handler = Process.Start(new ProcessStartInfo { FileName = link.Address, UseShellExecute = true });
    }
}