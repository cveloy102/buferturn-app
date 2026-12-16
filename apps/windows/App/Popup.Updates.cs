using System.Diagnostics;
using BuferTurn.Updates;

namespace BuferTurn;

internal sealed partial class Popup
{
    Button? updateBanner, updateCheck;
    ConfiguredUpdate? updateConfig;
    WindowsReleaseOffer? updateOffer;
    CancellationTokenSource? updateCheckRun;

    void InitializeUpdateUi()
    {
        updateConfig = ConfiguredUpdate.Read();
        bool fullLayout = updateConfig != null;
#if BUFERTURN_ISOLATED_QA
        fullLayout |= nativeQaFullUpdateLayout;
#endif
        if (!fullLayout)
        {
            var info = (System.Reflection.AssemblyInformationalVersionAttribute?)Attribute.GetCustomAttribute(
                typeof(Popup).Assembly, typeof(System.Reflection.AssemblyInformationalVersionAttribute));
            string version = (info?.InformationalVersion ?? "локальная версия").Split('+')[0];
            config.Controls.Add(Caption($"Версия {version}. Обновления в этой сборке отключены.",
                new Rectangle(22, 369, 376, 40), Theme.Muted, Theme.Body(9), wrap: true));
            SetSettingsContentHeight(416);
            return;
        }
        updateBanner = Theme.Button("Обновить", new(305, 476, 105, 32), (_, _) => OpenUpdateDialog());
        updateBanner.Anchor = AnchorStyles.Bottom | AnchorStyles.Right;
        updateBanner.AccessibleName = "Установить обновление BuferTURN";
        updateBanner.Visible = false;
        tips.SetToolTip(updateBanner, "Открыть параметры установки обновления");
        sheet.Controls.Add(updateBanner);
        updateCheck = Theme.Button("Проверить обновления", new(22, 373, 388, 44), (_, _) => _ = CheckForRelease(manual: true));
        updateCheck.TabIndex = 6;
        config.Controls.Add(updateCheck);
        SetSettingsContentHeight(updateCheck.Bottom + 6);
    }

    async Task CheckForRelease(bool manual)
    {
        if (updateConfig is not { } config || updateCheckRun != null || Disposing ||
            (!manual && !config.TakeDailySlot())) return;
        if (manual) _ = config.TakeDailySlot();
        using var source = new CancellationTokenSource();
        updateCheckRun = source;
        if (manual && updateCheck != null) { updateCheck.Enabled = false; updateCheck.Text = "Проверяю…"; }
        try
        {
            using var client = new WindowsReleaseClient(config.Version, config.Build, config.Verification, config.Key);
            var found = await client.CheckAsync(source.Token);
            if (IsDisposed || Disposing) return;
            ShowUpdateOffer(found);
            if (manual) Status(found == null ? "У вас актуальная версия." : $"Доступна версия {found.Version.Value}.");
        }
        catch (Exception error) when (error is HttpRequestException or UpdateRejected or OperationCanceledException or IOException)
        {
            if (!IsDisposed && !Disposing)
            {
                ShowUpdateOffer(null);
                if (manual) Status("Не удалось проверить обновления. Попробуйте ещё раз.", true);
            }
        }
        finally
        {
            updateCheckRun = null;
            if (updateCheck != null && !Disposing && !IsDisposed) { updateCheck.Enabled = true; updateCheck.Text = "Проверить обновления"; }
        }
    }

    void ShowUpdateOffer(WindowsReleaseOffer? found)
    {
        updateOffer = found;
        if (updateBanner == null) return;
        note.Width = LogicalToDeviceUnits(found == null ? 388 : 270);
        updateBanner.Visible = found != null;
        if (found != null) tips.SetToolTip(updateBanner, $"Установить версию {found.Version.Value}");
    }

    void OpenUpdateDialog()
    {
        if (FocusOwnedUpdate()) return;
        if (updateConfig is not { } configuration || updateOffer is not { } offer) return;
        using var dialog = new UpdateDialog(configuration.Version.Value, offer.Version.Value,
            githubDigest: configuration.Verification == WindowsUpdateVerification.GitHubDigest);
        dialog.OnDownload = async (progress, cancellation) =>
        {
            using var client = new WindowsReleaseClient(configuration.Version, configuration.Build,
                configuration.Verification, configuration.Key);
            try
            {
                var file = await client.StageAsync(offer, Path.Combine(configuration.Directory, "Staging"),
                    progress, cancellation);
                await client.HandoffAsync(file, path =>
                {
                    var psi = WindowsSetupLaunch.ForUpdate(path, Environment.ProcessId);
                    using var process = Process.Start(psi) ?? throw new InvalidOperationException("No installer process.");
                }, cancellation);
            }
            catch (UpdateRejected error) when (error.Reason == "offer-changed")
            {
                if (!IsDisposed && !Disposing) ShowUpdateOffer(null);
                throw;
            }
        };
        _ = ShowOwnedUpdateDialog(dialog);
        if (dialog.HandedOff) QuitRequested?.Invoke();
    }
}