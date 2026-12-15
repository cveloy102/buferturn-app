using System.Net;

namespace BuferTurn;

internal sealed partial class Popup
{
    enum FeedState { Waiting, Current, Stale }
    readonly FeedSchedule feedSchedule;
    readonly System.Windows.Forms.Timer feedTimer = new() { Interval = 750 };
    CancellationTokenSource? refreshing;
    Entry[] shared = [], feed = [];
    FeedState feedState = FeedState.Waiting;
    bool refreshOnReturn;

    bool FeedVisible => Visible && page == Page.Feed && !Paused && relay != null && !Disposing && !IsDisposed;

    void StartOrStopFeed(bool eager = false)
    {
        if (!FeedVisible)
        {
            feedTimer.Stop();
            refreshing?.Cancel();
            return;
        }
        feedTimer.Start();
        if (eager)
        {
            feedSchedule.Request();
            // Hide/show during a pending call must schedule a fresh poll after cancellation.
            if (refreshing != null) refreshOnReturn = true;
        }
        _ = RefreshFeedIfDue();
    }

    void ForgetFeed()
    {
        refreshing?.Cancel();
        shared = feed = [];
        feedState = FeedState.Waiting;
        feedSchedule.Reset();
    }

    async Task RefreshFeedIfDue()
    {
        if (!FeedVisible || active != null || refreshing != null || relay is not { } api
            || !feedSchedule.TryBegin()) return;

        using var attempt = new CancellationTokenSource();
        refreshing = attempt;
        try
        {
            var next = await api.RefreshAsync(shared, attempt.Token);
            attempt.Token.ThrowIfCancellationRequested();
            await ApplyFeed(next, attempt.Token);
            feedSchedule.Complete(true);
        }
        catch (OperationCanceledException) when (attempt.IsCancellationRequested)
        {
            // Closing the tray, opening settings, and disabling the feed are silent cancellations.
        }
        catch (HttpRequestException ex) when (ex.StatusCode is HttpStatusCode.Unauthorized or HttpStatusCode.Forbidden)
        {
            if (!attempt.IsCancellationRequested && ReferenceEquals(api, relay) && !IsDisposed) AccessDenied(false);
        }
        catch (Exception)
        {
            // A timer error changes the connection state, never the existing items or a manual confirmation.
            if (!attempt.IsCancellationRequested && ReferenceEquals(api, relay) && FeedVisible)
            {
                feedSchedule.Complete(false);
                feedState = FeedState.Stale;
                RedrawState();
            }
        }
        finally
        {
            refreshing = null;
            if (refreshOnReturn && !IsDisposed && !Disposing)
            {
                refreshOnReturn = false;
                feedSchedule.Request();
            }
        }
    }

    async Task ApplyFeed(Entry[] next, CancellationToken ct)
    {
        // Hash large items off the WinForms thread; only the last verified snapshot reaches the UI.
        var projected = await Task.Run(() => FeedProjection.Unique(next.OrderByDescending(x => x.Created)), ct);
        ct.ThrowIfCancellationRequested();
        shared = next;
        feed = projected;
        feedState = FeedState.Current;
        Redraw();
    }

    async Task RefreshAfterMutation(Relay api, CancellationToken ct)
    {
        // Fetch a verified server snapshot immediately after a successful send/delete.
        try
        {
            await ApplyFeed(await api.RefreshAsync(shared, ct), ct);
            feedSchedule.Complete(true);
        }
        catch (HttpRequestException ex) when (ex.StatusCode is HttpStatusCode.Unauthorized or HttpStatusCode.Forbidden)
        {
            throw; // Only a definitive refusal drops the active credentials.
        }
        catch (Exception) when (!ct.IsCancellationRequested)
        {
            feedSchedule.Complete(false);
            feedState = FeedState.Stale;
            RedrawState();
        }
    }
}
