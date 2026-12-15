using System.Drawing.Drawing2D;

namespace BuferTurn;

internal sealed partial class HistoryList
{
    public void ShowItems(IEnumerable<Entry> entries)
    {
        var next = entries.ToArray();
        if (rows.Count == next.Length && rows.Select(row => row.Entry).SequenceEqual(next)) return;
        var selection = Selected?.Id;
        int previousSelection = selectedIndex, oldTop = TopIndex, sub = scroll - oldTop * ItemHeight;
        Guid? anchor = rows.Count > oldTop && scroll != 0 ? rows[oldTop].Entry.Id : null;
        double remaining = running ? goal - scroll : 0;
        StopMotion();
        var reusable = rows.ToDictionary(row => row.Entry);
        rows.Clear();
        int kept = -1, top = -1;
        foreach (var entry in next)
        {
            if (entry.Id == selection) kept = rows.Count;
            if (entry.Id == anchor) top = rows.Count;
            rows.Add(reusable.Remove(entry, out var existing) ? existing : new Row(entry));
        }
        foreach (var row in reusable.Values) row.Dispose();
        selectedIndex = rows.Count == 0 ? -1 : kept >= 0 ? kept : Math.Clamp(previousSelection, 0, rows.Count - 1);
        scroll = anchor == null ? 0 : Math.Clamp((top >= 0 ? top : oldTop) * ItemHeight + sub, 0, maxScroll);
        LayoutScrollBar();
        if (remaining != 0 && Visible) BeginMotion(remaining);
        AccessibilityNotifyClients(AccessibleEvents.Reorder, -1);
    }

    protected override void OnPaint(PaintEventArgs e)
    {
        var area = Rectangle.Intersect(e.ClipRectangle, Viewport);
        if (area.IsEmpty || rows.Count == 0) return;
        var state = e.Graphics.Save();
        try
        {
            e.Graphics.SetClip(area, CombineMode.Intersect);
            int first = Math.Max(0, (scroll + area.Top) / ItemHeight);
            int last = Math.Min(rows.Count - 1, (scroll + area.Bottom - 1) / ItemHeight);
            for (int i = first; i <= last; i++)
                PaintRow(e.Graphics, GetItemRectangle(i), rows[i], i == selectedIndex);
        }
        finally { e.Graphics.Restore(state); }
    }

    protected override AccessibleObject CreateAccessibilityInstance() => new FeedAccessibility(this);

    sealed class FeedAccessibility(HistoryList owner) : ControlAccessibleObject(owner)
    {
        public override AccessibleRole Role => AccessibleRole.List;
        public override int GetChildCount() => owner.rows.Count;
        public override AccessibleObject? GetChild(int index) =>
            index >= 0 && index < owner.rows.Count ? new RowAccessibility(owner, owner.rows[index]) : null;
        public override AccessibleObject? GetSelected() => GetChild(owner.selectedIndex);
        public override AccessibleObject? GetFocused() => owner.Focused ? GetSelected() : null;
        public override AccessibleObject? HitTest(int x, int y)
        {
            int index = owner.IndexFromPoint(owner.PointToClient(new Point(x, y)));
            return index < 0 ? base.HitTest(x,y) : GetChild(index);
        }
    }

    sealed class RowAccessibility(HistoryList owner, Row row) : AccessibleObject
    {
        int Index => owner.rows.IndexOf(row);
        public override AccessibleRole Role => AccessibleRole.ListItem;
        public override AccessibleObject? Parent => owner.AccessibilityObject;
        public override string? Name { get => row.ToString(); set { } }
        public override string? DefaultAction => "Скопировать";

        public override Rectangle Bounds
        {
            get
            {
                if (Index < 0 || !owner.Visible) return Rectangle.Empty;
                var area = Rectangle.Intersect(owner.Viewport, owner.GetItemRectangle(Index));
                return area.Width == 0 || area.Height == 0 ? Rectangle.Empty : owner.RectangleToScreen(area);
            }
        }

        public override AccessibleStates State =>
            AccessibleStates.Selectable | AccessibleStates.Focusable |
            (Index == owner.selectedIndex ? AccessibleStates.Selected : AccessibleStates.None) |
            (Index == owner.selectedIndex && owner.Focused ? AccessibleStates.Focused : AccessibleStates.None) |
            (Bounds.IsEmpty ? AccessibleStates.Offscreen : AccessibleStates.None);

        public override void Select(AccessibleSelection flags)
        {
            if (Index < 0) return;
            if ((flags & (AccessibleSelection.TakeSelection | AccessibleSelection.AddSelection)) != 0) owner.SelectedIndex = Index;
            if ((flags & AccessibleSelection.TakeFocus) != 0) owner.Focus();
        }

        public override void DoDefaultAction()
        {
            if (Index < 0 || !owner.Visible) return;
            owner.SelectedIndex = Index;
            owner.CopyRequested?.Invoke();
        }

        public override AccessibleObject? Navigate(AccessibleNavigation direction) => direction switch
        {
            AccessibleNavigation.Next or AccessibleNavigation.Down => owner.AccessibilityObject.GetChild(Index + 1),
            AccessibleNavigation.Previous or AccessibleNavigation.Up => owner.AccessibilityObject.GetChild(Index - 1),
            _ => base.Navigate(direction)
        };
    }
}