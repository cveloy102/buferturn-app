#if BUFERTURN_ISOLATED_QA
using System.Diagnostics;
using System.Globalization;
using System.Runtime.InteropServices;

namespace BuferTurn;

internal sealed partial class Popup
{
    sealed class ScrollFixtureHost : Form
    {
        protected override bool ShowWithoutActivation => true;
    }

    sealed class ScrollTrace(HistoryList list) : NativeWindow
    {
        public readonly List<double> Input = [], WheelCost = [], PaintCost = [], Frames = [], Latency = [];
        public readonly List<int> Steps = [], WheelPositionSteps = [];
        double mark;
        int lastPosition;
        bool pending;
        public int Position => list.Items.Count == 0 ? 0
            : list.TopIndex * list.ItemHeight - list.GetItemRectangle(list.TopIndex).Top;
        public void Reset()
        {
            Input.Clear(); WheelCost.Clear(); PaintCost.Clear(); Frames.Clear(); Latency.Clear(); Steps.Clear(); WheelPositionSteps.Clear();
            lastPosition = Position;
            pending = false;
        }
        static double Now => Stopwatch.GetTimestamp() * 1000d / Stopwatch.Frequency;
        protected override void WndProc(ref Message m)
        {
            if (m.Msg == 0x20A)
            {
                mark = Now;
                Input.Add(mark);
                pending = true;
                int before = Position;
                base.WndProc(ref m);
                if (Position != before) WheelPositionSteps.Add(Math.Abs(Position - before));
                WheelCost.Add(Now - mark);
                return;
            }
            if (m.Msg == 0xF)
            {
                double started = Now;
                base.WndProc(ref m);
                double done = Now;
                if (Input.Count == 0) return;
                PaintCost.Add(done - started);
                int position = Position;
                if (position == lastPosition) return;
                Steps.Add(Math.Abs(position - lastPosition));
                lastPosition = position;
                Frames.Add(done);
                if (pending) { Latency.Add(done - mark); pending = false; }
                return;
            }
            base.WndProc(ref m);
        }
        static string Stats(IEnumerable<double> points)
        {
            var data = points.Order().ToArray();
            if (data.Length == 0) return "n=0";
            double P(double rank) => data[Math.Clamp((int)Math.Ceiling(data.Length * rank) - 1, 0, data.Length - 1)];
            return FormattableString.Invariant($"n={data.Length} p50={P(.5):F2} p95={P(.95):F2} max={data[^1]:F2} >25={data.Count(x => x > 25)} >50={data.Count(x => x > 50)}");
        }
        public string[] Report(string name) =>
        [
            $"{name}: wheel={Input.Count}, paints={PaintCost.Count}, motion frames={Frames.Count}",
            "  input interval ms   " + Stats(Input.Zip(Input.Skip(1), (a,b) => b-a)),
            "  frame interval ms   " + Stats(Frames.Zip(Frames.Skip(1), (a,b) => b-a)),
            "  first response ms   " + Stats(Latency),
            "  paint per frame ms  " + Stats(PaintCost),
            "  wheel handler ms    " + Stats(WheelCost),
            "  immediate wheel px  " + Stats(WheelPositionSteps.Select(x => (double)x)),
            "  frame position px   " + Stats(Steps.Select(x => (double)x))
        ];
    }

    [DllImport("user32.dll", EntryPoint = "SendMessageW")]
    static extern nint SendScrollFixtureMessage(nint hwnd, uint msg, nint wParam, nint lParam);

    internal static int RunScrollReport(string reportPath)
    {
        var report = new List<string>();
        void Log(string text) { report.Add(text); File.WriteAllLines(reportPath, report); }
        using var window = new ScrollFixtureHost
        {
            ClientSize = new Size(388, 265), FormBorderStyle = FormBorderStyle.None, ShowInTaskbar = false,
            StartPosition = FormStartPosition.Manual, AutoScaleMode = AutoScaleMode.Dpi,
            AutoScaleDimensions = new SizeF(96,96), BackColor = Theme.Back
        };
        var screen = Screen.PrimaryScreen!;
        window.Location = new Point(screen.WorkingArea.Right - window.Width - 16, screen.WorkingArea.Bottom - window.Height - 16);
        var list = new HistoryList { Dock = DockStyle.Fill };
        window.Controls.Add(list);
        var fixture = FixturePng();
        var at = DateTimeOffset.UtcNow;
        var rows = Enumerable.Range(0, 50).Select(i => new Entry(Guid.NewGuid(), at.AddSeconds(-i),
            i % 4 == 0 ? fixture : Clip.FromText(i % 4 == 1
                ? $"Synthetic link {i} https://example.org/{i}" : $"Synthetic text record {i}. No real clipboard read."))
            ).ToArray();
        list.ShowItems(rows);
        var trace = new ScrollTrace(list);
        trace.AssignHandle(list.Handle);
        int result = 1;
        window.Shown += (_, _) => window.BeginInvoke((Action)(async () =>
        {
            try
            {
                var mode = MonitorRefresh.GetHz(Screen.FromControl(window));
                Log(FormattableString.Invariant($"DPI={list.DeviceDpi}; current display mode={mode} Hz; system wheel lines={SystemInformation.MouseWheelScrollLines}; rows={rows.Length}; client={list.ClientSize.Width}x{list.ClientSize.Height}."));
                Log("Programmatic WM_MOUSEWHEEL to the synthetic control only. Consecutive completed WM_PAINT frames with a changed top pixel; not physical scanout or a touchpad hardware measurement.");
                await Run("Detents", 120, 24, 43, 6);
                await Run("Fine deltas", 30, 48, 12, 24);
                list.TopIndex = 22;
                list.SelectedIndex = 24;
                _ = SendScrollFixtureMessage(list.Handle, 0x20A, new nint((-30 & 0xffff) << 16), 0);
                await Task.Delay(260);
                Guid selected = list.Selected!.Id;
                int oldIndex = list.TopIndex;
                int offset = list.GetItemRectangle(oldIndex).Top;
                var start = Stopwatch.GetTimestamp();
                var newest = new Entry(Guid.NewGuid(), at.AddSeconds(1), Clip.FromText("Synthetic newest row"));
                list.ShowItems([newest, .. rows.Take(49)]);
                double elapsed = Stopwatch.GetElapsedTime(start).TotalMilliseconds;
                Log(FormattableString.Invariant($"Refresh while scrolled: same item={list.TopIndex == oldIndex+1}; same fractional offset={list.GetItemRectangle(list.TopIndex).Top == offset}; same selection={list.Selected?.Id == selected}; updateMs={elapsed:F2}."));
                if (offset == 0 || list.TopIndex != oldIndex + 1 ||
                    list.GetItemRectangle(list.TopIndex).Top != offset || list.Selected?.Id != selected)
                    throw new InvalidOperationException("A fractional visible-row anchor was not preserved.");
                Log($"Confirmed actual fractional anchor: {offset} px.");
                _ = SendScrollFixtureMessage(list.Handle, 0x20A, new nint((-120 & 0xffff) << 16), 0);
                await Task.Delay(16);
                list.Hide();
                int stopped = trace.Position;
                await Task.Delay(220);
                if (trace.Position != stopped) throw new InvalidOperationException("Hidden list motion did not stop.");
                Log("PASS measure complete; motion paused when hidden.");
                result = 0;
            }
            catch (Exception error) { Log($"FAIL {error.GetType().Name}."); }
            finally
            {
                trace.ReleaseHandle();
                window.Close();
            }

            async Task Run(string name, int delta, int count, int cadence, int turn)
            {
                list.TopIndex = 0;
                await Task.Delay(200);
                trace.Reset();
                var hwnd = list.Handle;
                for (int i = 0; i < count; i++)
                {
                    int sign = (i / turn) % 2 == 0 ? -1 : 1;
                    _ = SendScrollFixtureMessage(hwnd, 0x20A, new nint((sign * delta & 0xffff) << 16), 0);
                    await Task.Delay(cadence);
                }
                await Task.Delay(210);
                foreach (string line in trace.Report(name)) Log(line);
            }
        }));
        Application.Run(window);
        return result;
    }
}
#endif