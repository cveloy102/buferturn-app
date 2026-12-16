using System.ComponentModel;
using BuferTurn.Updates;

namespace BuferTurn;

internal sealed class UpdateDialog : Form
{
    readonly Button primary, cancel;
    readonly Label message;
    readonly ProgressBar bar;
    CancellationTokenSource? operation;
    readonly bool preview, githubDigest;
    public bool HandedOff { get; private set; }
    [System.ComponentModel.DesignerSerializationVisibility(System.ComponentModel.DesignerSerializationVisibility.Hidden)]
    public Func<IProgress<int>,CancellationToken,Task>? OnDownload { private get; set; }

    public UpdateDialog(string from, string to, bool preview = false, bool githubDigest = false)
    {
        this.preview = preview;
        this.githubDigest = githubDigest;
        AutoScaleDimensions = new SizeF(96,96);
        AutoScaleMode = AutoScaleMode.Dpi;
        ClientSize = new Size(458, 243);
        BackColor = Theme.Back; ForeColor = Theme.Ink;
        FormBorderStyle = FormBorderStyle.FixedDialog;
        StartPosition = FormStartPosition.CenterParent;
        MaximizeBox = false; MinimizeBox = false; ShowInTaskbar = false;
        Text = "BuferTURN · обновление";
        var tag = new Label { Text = "ОБНОВЛЕНИЕ / WINDOWS", Font = Theme.Mono(9), ForeColor = Theme.Accent,
            Bounds = new Rectangle(22, 16, 416, 25), UseMnemonic = false };
        var heading = new Label { Text = "Новая версия BuferTURN", Font = Theme.Display(16), ForeColor = Theme.Ink,
            Bounds = new Rectangle(22, 42, 416, 38), UseMnemonic = false };
        string body = githubDigest
            ? $"{from} → {to}. Источник: GitHub Releases. Windows может предупредить о неподписанном установщике."
            : $"{from} → {to}. История и привязка не изменятся.";
        message = new Label { Text = body, Font = Theme.Body(10),
            ForeColor = Theme.Muted, Bounds = new Rectangle(22, 90, 414, 58), UseMnemonic = false };
        bar = new ProgressBar { Bounds = new Rectangle(22, 153, 414, 12), Visible = false,
            AccessibleName = "Загрузка проверяемого установщика" };
        cancel = Theme.Button("Отмена", new Rectangle(22, 181, 120, 42), (_, _) =>
        { if (operation is { } pending) pending.Cancel(); else Close(); });
        primary = Theme.Button("Скачать и установить", new Rectangle(209, 181, 227, 42), async (_, _) => await Download(),
            Theme.ButtonKind.Primary);
        Controls.AddRange([tag, heading, message, bar, cancel, primary]);
        AcceptButton = primary; CancelButton = cancel;
        // Set explicitly: Escape invokes the action, but must not imply
        // DialogResult.Cancel while a download is still being cancelled.
        cancel.DialogResult = DialogResult.None;
        Disposed += (_, _) => { tag.Font.Dispose(); heading.Font.Dispose(); message.Font.Dispose(); };
        FormClosing += (_, e) => { if (operation != null && !HandedOff) { e.Cancel = true; operation.Cancel(); } };
    }

    protected override bool ShowWithoutActivation => preview;

#if BUFERTURN_ISOLATED_QA
    internal static int RenderDigestOffer(string folder)
    {
        Directory.CreateDirectory(folder);
        using var window = new UpdateDialog("1.0.0-rc.2", "1.0.0-rc.3", preview: true, githubDigest: true);
        // Draw a synthetic frame without Show/Application.Run or any interaction
        // with the user's open apps, profile, clipboard, or network.
        window.CreateControl();
        Size required = TextRenderer.MeasureText(window.message.Text, window.message.Font,
            new Size(window.message.Width, int.MaxValue), TextFormatFlags.WordBreak | TextFormatFlags.NoPrefix);
        if (!window.message.Text.Contains("GitHub Releases", StringComparison.Ordinal) ||
            required.Height > window.message.Height) return 83;
        using var image = new Bitmap(window.ClientSize.Width, window.ClientSize.Height);
        using (var frame = Graphics.FromImage(image))
        {
            frame.Clear(window.BackColor);
            foreach (Control child in window.Controls)
            {
                if (child == window.bar) continue;
                _ = child.Handle;
                using var tile = new Bitmap(child.Width, child.Height);
                child.DrawToBitmap(tile, new Rectangle(Point.Empty, child.Size));
                frame.DrawImageUnscaled(tile, child.Location);
            }
        }
        image.Save(Path.Combine(folder, "digest-offer.png"), System.Drawing.Imaging.ImageFormat.Png);
        File.WriteAllText(Path.Combine(folder, "report.txt"),
            $"PASS: offscreen explicit GitHub digest confirmation; wrapped label {required.Height}/{window.message.Height}px.");
        return 0;
    }

    internal static int RunPreview(string folder)
    {
        Directory.CreateDirectory(folder);
        using var window = new UpdateDialog("1.0.0-feed.qa.4", "1.0.0-feed.qa.5", preview: true);
        int result = 1;
        window.Shown += (_, _) => window.BeginInvoke((Action)(async () =>
        {
            try
            {
                void Capture(string name)
                {
                    using var image = new Bitmap(window.Width, window.Height);
                    window.DrawToBitmap(image, new Rectangle(0, 0, window.Width, window.Height));
                    image.Save(Path.Combine(folder, name), System.Drawing.Imaging.ImageFormat.Png);
                }
                Capture("01-offer.png");
                window.OnDownload = async (progress, cancellation) =>
                {
                    progress.Report(53);
                    await Task.Delay(10_000, cancellation);
                };
                window.primary.PerformClick();
                await Task.Delay(175);
                if (!window.bar.Visible || window.bar.Value != 53 || window.primary.Enabled)
                    throw new InvalidOperationException();
                Capture("02-progress.png");
                window.cancel.PerformClick();
                for (int i = 0; i < 20 && window.operation != null; i++) await Task.Delay(20);
                if (window.operation != null || window.HandedOff || !window.primary.Enabled ||
                    !window.message.Text.StartsWith("Загрузка остановлена", StringComparison.Ordinal))
                    throw new InvalidOperationException();
                window.OnDownload = (_, _) => throw new IOException("Synthetic test failure.");
                window.primary.PerformClick();
                if (window.HandedOff || window.primary.Text != "Повторить" || !window.primary.Enabled)
                    throw new InvalidOperationException();
                Capture("03-retry.png");
                File.WriteAllText(Path.Combine(folder, "report.txt"), "PASS: offer, progress, cancellation, neutral retry; no network or real launch.");
                result = 0;
            }
            catch (Exception error)
            {
                File.WriteAllText(Path.Combine(folder, "report.txt"), "FAIL: " + error.GetType().Name);
            }
            finally { window.Close(); }
        }));
        Application.Run(window);
        return result;
    }
#endif
    async Task Download()
    {
        if (operation != null || OnDownload is not { } start) return;
        using var source = new CancellationTokenSource();
        operation = source;
        primary.Enabled = false;
        bar.Visible = true;
        bar.Value = 0;
        message.Text = githubDigest ? "Загружаю установщик и проверяю SHA-256…" : "Загружаю и проверяю подпись и файл…";
        message.ForeColor = Theme.Muted;
        try
        {
            var progress = new Progress<int>(n => { if (!IsDisposed) bar.Value = Math.Clamp(n, 0, 100); });
            await start(progress, source.Token);
            HandedOff = true;
            Close();
        }
        catch (OperationCanceledException) { message.Text = "Загрузка остановлена. Можно попробовать снова."; }
        catch (Exception error) when (error is HttpRequestException or UpdateRejected or IOException or Win32Exception
            or UnauthorizedAccessException or InvalidOperationException)
        {
            message.ForeColor = Theme.Danger;
            message.Text = error is UpdateRejected { Reason: "offer-changed" }
                ? "Список релизов изменился. Закройте окно и проверьте обновления снова."
                : "Установщик не запущен: не удалось скачать или подтвердить файл. Можно повторить.";
            primary.Text = "Повторить";
        }
        finally { operation = null; if (!IsDisposed) primary.Enabled = true; }
    }
}