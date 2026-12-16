using BuferTurn.Updates;

namespace BuferTurn.Setup;

internal static class SetupFeedback
{
    public static string Describe(Exception failure)
    {
        if (failure is UpdateRejected { Reason: "not-an-upgrade" })
            return "Эта версия не новее установленной.";
        if (failure is UpdateRejected rejected)
            return "Установка остановлена. Код: " + rejected.Reason + ".";
        if (failure is IOException && (failure.HResult & 0xffff) is 32 or 33)
            return "Windows сообщает, что файл занят. Код: " + failure.HResult.ToString("X8") + ".";
        if (failure is UnauthorizedAccessException)
            return "Windows отказала в доступе. Код: " + failure.HResult.ToString("X8") + ".";
        // Never display Exception.Message: it may expose local paths or COM details.
        return "Не удалось завершить установку. Код: " + failure.HResult.ToString("X8") + ".";
    }
}
