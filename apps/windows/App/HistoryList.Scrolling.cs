using System.Diagnostics;
using System.Drawing.Drawing2D;
using System.Runtime.InteropServices;

namespace BuferTurn;

internal sealed partial class HistoryList
{
    readonly List<Row> rows = new();
    readonly VScrollBar bar = new() { TabStop = false, AccessibleName = "Прокрутка ленты" };
    int selectedIndex = -1, scroll, frameGeneration, queuedFrame;
    int maxScroll => Math.Max(0, rows.Count * ItemHeight - ClientSize.Height);
    bool hasBar, updatingBar, running;
    double from, goal;
    int durationMs;
    long began;
    public int ItemHeight { get; private set; } = 68;
    public IReadOnlyList<object> Items => rows;
    [System.ComponentModel.DesignerSerializationVisibility(System.ComponentModel.DesignerSerializationVisibility.Hidden)]
    internal int TopIndex
    {
        get => rows.Count == 0 ? 0 : Math.Min(rows.Count - 1, scroll / ItemHeight);
        set { StopMotion(); SetOffset(Math.Clamp(value, 0, rows.Count) * ItemHeight); }
    }
    public object? SelectedItem => selectedIndex < 0 || selectedIndex >= rows.Count ? null : rows[selectedIndex];
    [System.ComponentModel.DesignerSerializationVisibility(System.ComponentModel.DesignerSerializationVisibility.Hidden)]
    internal int SelectedIndex
    {
        get => selectedIndex;
        set => SelectIndex(value, ensureVisible: true);
    }
    public string GetItemText(object item) => item.ToString() ?? "";

    public HistoryList()
    {
        SetStyle(ControlStyles.UserPaint | ControlStyles.AllPaintingInWmPaint | ControlStyles.OptimizedDoubleBuffer |
            ControlStyles.ResizeRedraw | ControlStyles.Selectable | ControlStyles.StandardClick |
            ControlStyles.StandardDoubleClick, true);
        BackColor = Theme.Back;
        ForeColor = Theme.Ink;
        Font = Theme.Body(10.2f);
        TabStop = true;
        AccessibleRole = AccessibleRole.List;
        AccessibleName = "Лента группы";
        AccessibleDescription = "Выберите запись стрелками. Enter или Ctrl+C копирует её. Ctrl+Enter открывает ссылку; Shift+F10 показывает действия.";
        Controls.Add(bar);
        bar.ValueChanged += (_, _) =>
        {
            if (updatingBar) return;
            StopMotion();
            SetOffset(bar.Value);
        };
        bar.HandleCreated += (_, _) =>
        {
            if (!Theme.HighContrast && OperatingSystem.IsWindowsVersionAtLeast(10, 0, 17763))
                _ = SetWindowTheme(bar.Handle, "DarkMode_Explorer", null);
        };
    }

    [DllImport("uxtheme.dll", CharSet = CharSet.Unicode)]
    static extern int SetWindowTheme(nint handle, string app, string? ids);

    protected override void OnHandleCreated(EventArgs e)
    {
        base.OnHandleCreated(e);
        ReflowDpi();
    }

    protected override void OnHandleDestroyed(EventArgs e)
    {
        StopMotion();
        base.OnHandleDestroyed(e);
    }

    protected override void OnDpiChangedAfterParent(EventArgs e)
    {
        base.OnDpiChangedAfterParent(e);
        ReflowDpi();
    }

    void ReflowDpi()
    {
        int previous = ItemHeight;
        ItemHeight = Math.Max(1, LogicalToDeviceUnits(68));
        if (ItemHeight != previous)
        {
            thumbnailDpiEpoch++;
            foreach (var row in rows)
            {
                row.Thumb?.Dispose();
                row.Thumb = null;
                row.ThumbTried = false;
            }
        }
        StopMotion();
        SetOffset((int)Math.Round(scroll * (double)ItemHeight / previous));
        LayoutScrollBar();
    }

    protected override void OnSizeChanged(EventArgs e)
    {
        base.OnSizeChanged(e);
        LayoutScrollBar();
    }

    protected override void OnVisibleChanged(EventArgs e)
    {
        base.OnVisibleChanged(e);
        if (!Visible) StopMotion();
    }

    int ViewportWidth => Math.Max(0, ClientSize.Width - (hasBar ? bar.Width : 0));
    Rectangle Viewport => new(0, 0, ViewportWidth, ClientSize.Height);

    void LayoutScrollBar()
    {
        if (Disposing || IsDisposed) return;
        hasBar = maxScroll > 0;
        bar.Visible = hasBar;
        int width = LogicalToDeviceUnits(15);
        bar.Bounds = new(Math.Max(0, ClientSize.Width - width), 0, width, ClientSize.Height);
        scroll = Math.Clamp(scroll, 0, maxScroll);
        SyncBar();
        Invalidate();
    }

    void SyncBar()
    {
        if (!hasBar || Disposing || IsDisposed) return;
        updatingBar = true;
        try
        {
            bar.Maximum = Math.Max(0, rows.Count * ItemHeight - 1);
            bar.LargeChange = Math.Max(1, ClientSize.Height);
            bar.SmallChange = Math.Max(1, ItemHeight / 3);
            bar.Value = scroll;
        }
        finally { updatingBar = false; }
    }

    void SetOffset(int next)
    {
        next = Math.Clamp(next, 0, maxScroll);
        if (next == scroll) return;
        scroll = next;
        SyncBar();
        Invalidate(Viewport);
    }

    public Rectangle GetItemRectangle(int index) => new(0, index * ItemHeight - scroll, ViewportWidth, ItemHeight);

    int IndexFromPoint(Point point) =>
        Viewport.Contains(point) && (scroll + point.Y) / ItemHeight < rows.Count
            ? (scroll + point.Y) / ItemHeight : -1;

    void SelectIndex(int value, bool ensureVisible)
    {
        value = Math.Clamp(value, -1, rows.Count - 1);
        int old = selectedIndex;
        selectedIndex = value;
        if (value >= 0 && ensureVisible)
        {
            var item = GetItemRectangle(value);
            if (item.Top < 0 || item.Bottom > ClientSize.Height)
            {
                StopMotion();
                SetOffset(item.Top < 0 ? value * ItemHeight : (value + 1) * ItemHeight - ClientSize.Height);
            }
        }
        if (old == value) return;
        if (old >= 0) Invalidate(GetItemRectangle(old));
        if (value >= 0)
        {
            Invalidate(GetItemRectangle(value));
            AccessibilityNotifyClients(AccessibleEvents.Selection, value + 1);
        }
    }

    protected override void OnGotFocus(EventArgs e)
    {
        base.OnGotFocus(e);
        if (selectedIndex >= 0) Invalidate(GetItemRectangle(selectedIndex));
    }

    protected override void OnLostFocus(EventArgs e)
    {
        base.OnLostFocus(e);
        if (selectedIndex >= 0) Invalidate(GetItemRectangle(selectedIndex));
    }

    protected override bool IsInputKey(Keys keyData) =>
        (keyData & Keys.KeyCode) is Keys.Up or Keys.Down or Keys.PageUp or Keys.PageDown or Keys.Home or Keys.End
        || base.IsInputKey(keyData);

    protected override void OnKeyDown(KeyEventArgs e)
    {
        int jump = Math.Max(1, ClientSize.Height / ItemHeight);
        int next = e.KeyCode switch
        {
            Keys.Up => selectedIndex - 1, Keys.Down => selectedIndex + 1,
            Keys.Home => 0, Keys.End => rows.Count - 1,
            Keys.PageUp => selectedIndex - jump, Keys.PageDown => selectedIndex + jump,
            _ => int.MinValue
        };
        if (next == int.MinValue || rows.Count == 0) { base.OnKeyDown(e); return; }
        SelectedIndex = Math.Clamp(next, 0, rows.Count - 1);
        e.Handled = true;
    }

    protected override void OnMouseWheel(MouseEventArgs e)
    {
        int lines = SystemInformation.MouseWheelScrollLines;
        if (!hasBar || lines == 0 || e.Delta == 0) { base.OnMouseWheel(e); return; }
        if (e is HandledMouseEventArgs handled) handled.Handled = true;
        SetActionTooltip(null);
        int pixels = lines < 0 ? ClientSize.Height : lines * ItemHeight;
        BeginMotion(-e.Delta * pixels / 120d);
    }

    void BeginMotion(double shift)
    {
        if (running) AnimateFrame();
        double target = Math.Clamp((running ? goal : scroll) + shift, 0d, maxScroll);
        if (Math.Abs(target - scroll) < 1) return;
        from = scroll;
        goal = target;
        if (!SystemInformation.IsListBoxSmoothScrollingEnabled)
        {
            StopMotion();
            SetOffset((int)Math.Round(target));
            return;
        }
        durationMs = (int)Math.Clamp(105 + Math.Abs(goal - from) * .12, 107, 180);
        began = Stopwatch.GetTimestamp();
        if (running) return;
        running = true;
        int epoch = Interlocked.Increment(ref frameGeneration);
        int refresh = MonitorRefresh.GetHz(Screen.FromControl(this));
        _ = Task.Run(() =>
        {
            using var clock = new ScrollFrameClock(refresh);
            while (Volatile.Read(ref frameGeneration) == epoch)
            {
                clock.Wait();
                if (Volatile.Read(ref frameGeneration) != epoch) break;
                if (Interlocked.CompareExchange(ref queuedFrame, epoch, 0) != 0) continue;
                try
                {
                    BeginInvoke(() =>
                    {
                        _ = Interlocked.CompareExchange(ref queuedFrame, 0, epoch);
                        if (Volatile.Read(ref frameGeneration) == epoch) AnimateFrame();
                    });
                }
                catch (InvalidOperationException)
                {
                    _ = Interlocked.CompareExchange(ref queuedFrame, 0, epoch);
                    break;
                }
            }
        });
    }

    void AnimateFrame()
    {
        if (!running) return;
        double t = Math.Clamp(Stopwatch.GetElapsedTime(began).TotalMilliseconds / durationMs, 0, 1);
        double e = 1 - Math.Pow(1 - t, 3);
        SetOffset((int)Math.Round(from + (goal - from) * e));
        if (t >= 1) StopMotion();
    }

    void StopMotion()
    {
        if (!running) return;
        running = false;
        Interlocked.Increment(ref frameGeneration);
        Interlocked.Exchange(ref queuedFrame, 0);
    }
}