using Microsoft.Win32.SafeHandles;
using System.Runtime.InteropServices;

namespace BuferTurn;

// One process-private waitable timer, owned by the active scroll worker. Never
// changes Windows' timer resolution or spins when there is no motion.
internal sealed class ScrollFrameClock : IDisposable
{
    const uint HighResolution = 0x2;
    const uint SynchronizeAndModify = 0x00100002;
    readonly SafeWaitHandle? timer;
    readonly long relative100ns;
    readonly int fallbackMs;

    public ScrollFrameClock(int hz)
    {
        double ms = 1000.0 / (hz > 0 ? hz : 60);
        relative100ns = -(long)Math.Round(10_000 * ms);
        fallbackMs = Math.Max(1, (int)Math.Ceiling(ms));
        timer = CreateWaitableTimerEx(IntPtr.Zero, null, HighResolution, SynchronizeAndModify);
    }

    public void Wait()
    {
        long due = relative100ns;
        if (timer is { IsInvalid: false } && SetWaitableTimer(timer, ref due, 0, IntPtr.Zero, IntPtr.Zero, false))
            _ = WaitForSingleObject(timer, 250);
        else Thread.Sleep(fallbackMs);
    }

    public void Dispose() => timer?.Dispose();

    [DllImport("kernel32.dll", EntryPoint = "CreateWaitableTimerExW", CharSet = CharSet.Unicode)]
    static extern SafeWaitHandle CreateWaitableTimerEx(nint attributes, string? name, uint flags, uint desiredAccess);
    [DllImport("kernel32.dll")]
    [return: MarshalAs(UnmanagedType.Bool)]
    static extern bool SetWaitableTimer(SafeWaitHandle timer, ref long dueTime, int period, nint callback,
        nint state, [MarshalAs(UnmanagedType.Bool)] bool resume);
    [DllImport("kernel32.dll")]
    static extern uint WaitForSingleObject(SafeWaitHandle handle, uint timeout);
}