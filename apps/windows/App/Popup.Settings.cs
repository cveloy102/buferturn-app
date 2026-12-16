namespace BuferTurn;

internal sealed partial class Popup
{
    void SaveSnapshot()
    {
        retrySave = true;
        vault.Save(pairing, local, Paused, pending);
        retrySave = false;
    }

    void ChangePairing(Pairing? next)
    {
        var replacement = next == null ? null : openRelay(next);
        try { vault.Save(next, local, Paused); }
        catch { replacement?.Dispose(); throw; }
        ForgetFeed();
        relay?.Dispose();
        pairing = next;
        pending = null;
        relay = replacement;
        retrySave = false;
        ShowPage(Page.Feed);
    }

    void Connect()
    {
        string address;
        try { address = Pairing.NormalizeServer(server.Text.Trim()); }
        catch (ArgumentException)
        {
            Status("Укажите HTTPS-адрес без логина и параметров.", true);
            server.Focus();
            return;
        }

        if (code.TextLength == 0 && address == pairing?.Server && relay is { } api)
        {
            RunRemote("Проверяю подключение…", async ct =>
            {
                await api.ProbeAsync(ct);
                ct.ThrowIfCancellationRequested();
                Status("Подключение работает.");
            });
            return;
        }

        Activation activation;
        try { activation = new Activation(address, code.Text.Trim(), pending); }
        catch (ArgumentException)
        {
            Status("Вставьте одноразовый код ct2. целиком, без пробелов.", true);
            code.Focus();
            return;
        }
        if (Paired && !Confirm("Локальные записи сохранятся, но ленту прежней группы больше не будет видно.",
            "Заменить подключение?"))
        {
            ResetBox(code);
            return;
        }

        // Persist D before one-time consumption. On loss, the same code and device can retry safely.
        vault.Save(pairing, local, Paused, activation.Pending);
        pending = activation.Pending;
        retrySave = false;
        // A lost response must be retried with the same invitation and device.
        // Leave the protected input in memory until success, rejection, or explicit cancellation.
        RunRemote("Подключаю устройство…", async ct =>
        {
            using var candidate = openRelay(activation.Device);
            await candidate.ActivateAsync(activation, ct);
            ct.ThrowIfCancellationRequested();
            ChangePairing(activation.Device);
            Status(Paused ? "Подключено. Включите обмен в настройках." : "Устройство подключено.");
        }, activation: true);
    }

    void Forget()
    {
        if (!Confirm("Локальные записи и лента на сервере сохранятся.", "Забыть подключение?")) return;
        ChangePairing(null);
        Status("Подключение забыто. Отзыв доступа выполняется на сервере.");
    }

    void AccessDenied(bool activation)
    {
        if (activation)
        {
            ResetBox(code);
            pending = null; // A rejected replacement must not disconnect the active device.
        }
        else
        {
            ForgetFeed();
            relay?.Dispose();
            pairing = null;
            relay = null;
            pending = null;
        }
        try { SaveSnapshot(); }
        catch (Exception)
        {
            Redraw();
            Status("Доступ отклонён. Не удалось обновить настройки на ПК.", true);
            return;
        }
        Redraw();
        StartOrStopFeed();
        Status(activation ? "Код недействителен, уже использован или истёк."
            : "Доступ отозван. Подключите устройство с новым кодом.", true);
    }

    void TogglePause() => Do(() =>
    {
        if (active != null) return;
        if (Paused)
        {
            vault.Save(pairing, local, paused: false, pending);
            retrySave = false;
            Paused = false;
            Redraw();
            StartOrStopFeed(eager: true);
            Status("Обмен включён.");
            return;
        }
        // Persist before flipping state; never silently reactivate the network after a failed write.
        vault.Save(pairing, local, paused: true, pending);
        retrySave = false;
        Paused = true;
        ForgetFeed();
        Redraw();
        StartOrStopFeed();
        Status(PausedHint);
    });

    void RenderStartup(StartupRegistration.State state)
    {
        startAtLogin.Text = state switch
        {
            StartupRegistration.State.On => "Автозапуск при входе: включён",
            StartupRegistration.State.Off => "Автозапуск при входе: выключен",
            StartupRegistration.State.Other => "Автозапуск занят другой копией",
            _ => "Автозапуск недоступен"
        };
        startAtLogin.Enabled = state is StartupRegistration.State.On or StartupRegistration.State.Off;
    }

    void ToggleStartup()
    {
        try
        {
            var state = startup.Toggle();
            RenderStartup(state);
            Status(state is StartupRegistration.State.On ? "При входе BuferTURN появится в трее."
                : state is StartupRegistration.State.Off ? "Автозапуск выключен." : "Чужая настройка автозапуска не изменена.");
        }
        catch
        {
            RenderStartup(startup.Inspect());
            Status("Windows не разрешила изменить автозапуск.", true);
        }
    }
}
