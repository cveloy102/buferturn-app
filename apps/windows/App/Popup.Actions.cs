using System.Drawing.Drawing2D;
using System.Net;
using System.Runtime.InteropServices;
using System.Security.Cryptography;

namespace BuferTurn;

internal sealed partial class Popup
{
    void Status(string text, bool warn = false)
    {
        note.ForeColor = warn ? Theme.Danger : Theme.Muted;
        note.Text = text;
    }

    void Primary()
    {
        if (!Paired) { ShowPage(Page.Settings); return; }
        Do(PasteClipboard);
    }

    void PasteClipboard()
    {
        if (!FeedVisible || !clipboardFocus() || active != null || relay is not { } api) return;
        // The only OS-buffer read in the feed, reached by an explicit focused click or Ctrl+V.
        var clip = read();
        if (clip.ContainsCredential) throw new ClipboardIssue("Код можно вставить только в настройках.");
        if (feedState == FeedState.Current && feed.Any(x => x.Clip.SameContent(clip)))
        {
            Status("Такая запись уже есть в ленте.");
            return;
        }
        RunRemote("Добавляю в ленту…", async ct =>
        {
            await api.SendAsync(clip, ct);
            ct.ThrowIfCancellationRequested();
            await RefreshAfterMutation(api, ct);
            Status(feedState == FeedState.Stale ? "Добавлено. Лента обновится при восстановлении связи."
                : "Добавлено в общую ленту.");
        }, mutation: true);
    }

    Entry? SelectedCurrent()
    {
        if (settings || list.Selected is not { } item || item.Clip.ContainsCredential) return null;
        if (item.Created > DateTimeOffset.UtcNow - History.AgeLimit) return item;
        Do(Expire);
        Status("Срок хранения записи истёк.", true);
        return null;
    }

    void CopySelected(bool hide = true)
    {
        if (SelectedCurrent() is not { } item) return;
        write(item.Clip);
        Status("Скопировано в буфер Windows.");
        Copied?.Invoke();
        if (hide) Hide(); // Return focus to the previous app, ready to paste where intended.
    }

    void PreviewSelected()
    {
        if (SelectedCurrent() is not { Clip.Kind: ClipType.Png } item) return;
        using var image = NativeClipboard.Decode(item.Clip);
        using var preview = new Form
        {
            Text = $"Изображение · {image.Width} × {image.Height}", BackColor = Theme.Back, ForeColor = Theme.Ink,
            ShowInTaskbar = false, StartPosition = FormStartPosition.CenterParent, FormBorderStyle = FormBorderStyle.None,
            MinimizeBox = false, MaximizeBox = false, TopMost = TopMost, AutoScaleMode = AutoScaleMode.None
        };
        var work = Screen.FromControl(this).WorkingArea;
        preview.ClientSize = new(Math.Min(LogicalToDeviceUnits(568), work.Width - 48),
            Math.Min(LogicalToDeviceUnits(530), work.Height - 70));
        var heading = Caption($"PNG · {image.Width} × {image.Height}", Rectangle.Empty, Theme.Ink, Theme.Mono(10));
        heading.Padding = new Padding(LogicalToDeviceUnits(16), 0, 0, 0);
        heading.Dock = DockStyle.Top; heading.Height = LogicalToDeviceUnits(44);
        var picture = new PictureBox
        {
            SizeMode = PictureBoxSizeMode.Zoom, Image = image, AccessibleName = "Предпросмотр изображения PNG",
            AccessibleRole = AccessibleRole.Graphic, Dock = DockStyle.Fill, BackColor = Theme.Card
        };
        bool copy = false, save = false;
        var controls = new FlowLayoutPanel { Dock = DockStyle.Bottom, Height = LogicalToDeviceUnits(57),
            Padding = new Padding(LogicalToDeviceUnits(8)), WrapContents = false, FlowDirection = FlowDirection.RightToLeft };
        var close = Theme.Button("Закрыть", new(0, 0, LogicalToDeviceUnits(104), LogicalToDeviceUnits(40)), (_, _) => preview.Close());
        var saveBtn = Theme.Button("Сохранить PNG…", new(0, 0, LogicalToDeviceUnits(152), LogicalToDeviceUnits(40)), (_, _) => { save = true; preview.Close(); });
        var copyBtn = Theme.Button("Скопировать", new(0, 0, LogicalToDeviceUnits(122), LogicalToDeviceUnits(40)), (_, _) => { copy = true; preview.Close(); }, Theme.ButtonKind.Primary);
        close.DialogResult = DialogResult.Cancel;
        preview.CancelButton = close;
        preview.Shown += (_, _) => close.Focus();
        controls.Controls.AddRange([close, saveBtn, copyBtn]);
        preview.Controls.Add(picture);
        preview.Controls.Add(controls);
        preview.Controls.Add(heading);
        preview.KeyPreview = true;
        preview.KeyDown += (_, e) =>
        {
            if (e.Control && e.KeyCode == Keys.C) { copy = true; e.SuppressKeyPress = true; preview.Close(); }
        };
        // Do not change selection or touch the system buffer by opening a preview.
        WithOverlay(() => preview.ShowDialog(this));
        picture.Image = null;
        if (save) SavePng(item);
        if (copy && item.Created > DateTimeOffset.UtcNow - History.AgeLimit)
        {
            write(item.Clip);
            Status("Изображение скопировано.");
            Copied?.Invoke();
            Hide();
        }
    }

    T WithOverlay<T>(Func<T> action)
    {
        overlays++;
        try { return action(); }
        finally { overlays--; }
    }

    static string? ChoosePng(IWin32Window owner)
    {
        using var dialog = new SaveFileDialog { Filter = "Изображение PNG (*.png)|*.png", FileName = "BuferTURN.png",
            DefaultExt = "png", AddExtension = true, OverwritePrompt = true, CheckPathExists = true,
            Title = "Сохранить PNG" };
        return dialog.ShowDialog(owner) == DialogResult.OK ? dialog.FileName : null;
    }

    void SaveSelectedPng()
    {
        if (SelectedCurrent() is { Clip.Kind: ClipType.Png } item) SavePng(item);
    }

    void SavePng(Entry item)
    {
        if (item.Clip.Kind != ClipType.Png || item.Created <= DateTimeOffset.UtcNow - History.AgeLimit) return;
        using var checkedImage = NativeClipboard.Decode(item.Clip);
        var chosen = WithOverlay(() => choosePng(this));
        if (chosen == null) return;
        var path = Path.GetFullPath(chosen);
        var overwrite = File.Exists(path); // The WinForms dialog confirms an existing target.
        var temp = Path.Combine(Path.GetDirectoryName(path)!, ".buferturn-" + Guid.NewGuid().ToString("N") + ".png");
        try
        {
            using (var stream = new FileStream(temp, FileMode.CreateNew, FileAccess.Write, FileShare.None))
            {
                stream.Write(item.Clip.Bytes);
                stream.Flush(flushToDisk: true);
            }
            File.Move(temp, path, overwrite);
        }
        finally { if (File.Exists(temp)) File.Delete(temp); }
        Status("PNG сохранён.");
    }

    void SaveLocal(Clip clip)
    {
        if (Paused || clip.ContainsCredential) return;
        ChangeLocal(next => next.Add(Entry.New(clip), DateTimeOffset.UtcNow));
        Status("Копия сохранена в локальном архиве.");
    }

    void ArchiveSelected()
    {
        if (!archive && SelectedCurrent() is { } item) SaveLocal(item.Clip);
    }

    void ChangeLocal(Action<History> change)
    {
        var next = local.Clone();
        change(next);
        vault.Save(pairing, next, Paused, pending);
        retrySave = false;
        local = next;
        Redraw();
    }

    bool Confirm(string text, string title) => WithOverlay(() => MessageBox.Show(this, text, title,
        MessageBoxButtons.YesNo, MessageBoxIcon.Warning, MessageBoxDefaultButton.Button2)) == DialogResult.Yes;

    void ClearLocal()
    {
        if (local.Items.Count != 0 && Confirm("Очистить только локальные копии? Общая лента не изменится.", "Локальный архив"))
        {
            ChangeLocal(next => next.Clear());
            Status("Локальный архив очищен.");
        }
    }

    void RemoveSelected()
    {
        if (SelectedCurrent() is not { } item || !archive && (active != null || Paused)) return;
        if (archive)
        {
            if (!Confirm("Удалить только локальную копию?", "Локальный архив")) return;
            ChangeLocal(next => next.Remove(item.Id));
            Status("Локальная копия удалена.");
            return;
        }
        if (relay is not { } api || !Confirm("Удалить совпадающие копии этой записи из ленты у всех устройств?",
            "Удалить из группы")) return;
        RunRemote("Удаляю из ленты…", async ct =>
        {
            var copies = shared.Where(x => x.Clip.SameContent(item.Clip)).Select(x => x.Id).DefaultIfEmpty(item.Id).ToArray();
            foreach (var id in copies) await api.DeleteAsync(id, ct);
            await RefreshAfterMutation(api, ct);
            Status("Удалено из общей ленты.");
        }, mutation: true);
    }

    void Expire()
    {
        var now = DateTimeOffset.UtcNow;
        var remaining = shared.Where(x => x.Created > now - History.AgeLimit).ToArray();
        bool remoteChanged = remaining.Length != shared.Length;
        bool localChanged = local.Prune(now);
        if (remoteChanged)
        {
            shared = remaining;
            feed = FeedProjection.Unique(remaining);
        }
        if (localChanged || remoteChanged) Redraw();
        if (localChanged || retrySave) SaveSnapshot();
    }

    async void RunRemote(string text, Func<CancellationToken, Task> action, bool mutation = false, bool activation = false)
    {
        if (active != null) return;
        using var cancel = new CancellationTokenSource(TimeSpan.FromMinutes(2));
        active = cancel;
        refreshing?.Cancel();
        cancelRequested = false;
        RedrawState();
        Status(text);

        try { await action(cancel.Token); }
        catch (Exception ex)
        {
            if (IsDisposed || Disposing) return;
            if (ex is HttpRequestException { StatusCode: HttpStatusCode.Unauthorized or HttpStatusCode.Forbidden })
                AccessDenied(activation);
            else if (activation && cancelRequested && ex is OperationCanceledException)
                Status("Подключение отменено. Для повтора введите код заново.", true);
            else if (activation && ex is HttpRequestException { StatusCode: null } or OperationCanceledException)
                Status("Ответ не получен. Повторите с тем же одноразовым кодом.", true);
            else Report(ex, network: true, mutation);
        }
        finally
        {
            active = null;
            if (!IsDisposed && !Disposing)
            {
                Redraw();
                StartOrStopFeed(eager: activation);
                FocusDefault();
            }
        }
    }

    void CancelNetwork()
    {
        cancelRequested = true;
        if (settings) ResetBox(code);
        active?.Cancel();
    }

    void Do(Action fn)
    {
        try { fn(); }
        catch (Exception ex) { Report(ex); }
    }

    void Report(Exception ex, bool network = false, bool mutation = false)
    {
        // Only fixed application-owned messages: do not log bodies, URLs, codes, clipboard or exceptions.
        var message = ex switch
        {
            ClipboardIssue issue => issue.Message,
            HttpRequestException { StatusCode: HttpStatusCode.NotFound } => "Проверьте адрес сервера и путь к обмену.",
            HttpRequestException { StatusCode: HttpStatusCode.TooManyRequests or HttpStatusCode.ServiceUnavailable }
                => "Сервер занят. Повторите позже.",
            HttpRequestException { StatusCode: HttpStatusCode.RequestEntityTooLarge } => "Сервер не принял размер записи.",
            HttpRequestException { StatusCode: HttpStatusCode.Conflict } => "Конфликт записи. Лента обновится автоматически.",
            HttpRequestException { StatusCode: >= HttpStatusCode.MultipleChoices and < HttpStatusCode.BadRequest }
                => "Перенаправление запрещено. Введите конечный HTTPS-адрес.",
            HttpRequestException { HttpRequestError: HttpRequestError.SecureConnectionError } => "Не удалось проверить сертификат HTTPS.",
            HttpRequestException { StatusCode: null } or OperationCanceledException when mutation
                => "Результат не подтверждён. Проверьте ленту перед повтором.",
            HttpRequestException => "Нет связи. Проверьте адрес и сеть.",
            OperationCanceledException => cancelRequested ? "Действие отменено." : "Время ожидания истекло.",
            AuthenticationTagMismatchException => "Запись не прошла проверку подлинности.",
            InvalidDataException when network => "Сервер вернул неверные данные.",
            InvalidDataException => "Нужен текст или одиночное изображение до 5 МиБ.",
            ExternalException => "Буфер занят или формат недоступен.",
            IOException or CryptographicException or UnauthorizedAccessException => "Не удалось открыть хранилище или файл.",
            _ => "Не удалось выполнить действие."
        };
        Status(message, true);
    }

    protected override void Dispose(bool disposing)
    {
        if (disposing)
        {
            if (!code.IsDisposed && code.TextLength != 0) ResetBox(code);
            active?.Cancel();
            refreshing?.Cancel();
            feedTimer.Dispose();
            relay?.Dispose();
            rowMenu.Dispose();
            linkPicker.Dispose();
            updateCheckRun?.Cancel();
            tips.Dispose();
            expiry.Dispose();
        }
        base.Dispose(disposing);
    }
}
