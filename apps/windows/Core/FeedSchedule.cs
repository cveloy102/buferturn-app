using System.Security.Cryptography;

namespace BuferTurn;

/// <summary>Opening can bring the next poll forward, but never stack requests or bypass the minimum interval.</summary>
public sealed class FeedSchedule(Func<long>? clock = null)
{
    public const int IdleIntervalMs = 15_000;
    public const int MinimumGapMs = 1_500;
    const int MaxRetryMs = 60_000;
    readonly Func<long> now = clock ?? (() => Environment.TickCount64);
    long due, earliest = -MinimumGapMs;
    int failures;

    public void Request() => due = Math.Max(earliest, now());

    public bool TryBegin()
    {
        long time = now();
        if (time < due || time < earliest) return false;
        earliest = time + MinimumGapMs;
        return true;
    }

    public void Complete(bool success)
    {
        failures = success ? 0 : Math.Min(failures + 1, 3);
        due = now() + (success ? IdleIntervalMs : Math.Min(MaxRetryMs, 15_000 << failures));
    }

    public void Reset()
    {
        failures = 0;
        Request(); // Preserve the request gap when changing pages.
    }
}

public static class FeedProjection
{
    /// <summary>Exact kind and bytes, newest record wins. The raw authenticated snapshot remains intact.</summary>
    public static Entry[] Unique(IEnumerable<Entry> newestFirst)
    {
        var seen = new HashSet<(ClipType, string)>();
        return newestFirst.Where(e => seen.Add((e.Clip.Kind, Convert.ToHexString(SHA256.HashData(e.Clip.Bytes)))))
            .ToArray();
    }
}
