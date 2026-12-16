using System.Globalization;
using System.Net;
using System.Net.Sockets;

namespace BuferTurn;

public sealed record WebLink(string Address, Uri Parsed);

public static class WebLinks
{
    public const int Limit = 8;
    const int MaximumAddress = 2048;

    public static IReadOnlyList<WebLink> Extract(string text)
    {
        // Do not recognize a truncated prefix before a hidden control character.
        for (int i = 0; i < text.Length; i++)
        {
            char c = text[i];
            if (c == '\n' || (c == '\r' && i + 1 < text.Length && text[i + 1] == '\n')) continue;
            if (c < ' ' || c is >= '\x7f' and <= '\x9f') return [];
        }
        var links = new List<WebLink>();
        var reported = new HashSet<string>(StringComparer.Ordinal);
        var span = text.AsSpan();
        int cursor = 0;
        while (cursor < span.Length && links.Count < Limit)
        {
            int relative = span[cursor..].IndexOf("http", StringComparison.OrdinalIgnoreCase);
            if (relative < 0) break;
            int start = cursor + relative;
            cursor = start + 4;
            if (start != 0 && BlocksBoundary(span[start - 1])) continue;
            var tail = span[start..];
            int prefix = tail.StartsWith("https://", StringComparison.OrdinalIgnoreCase) ? 8 :
                tail.StartsWith("http://", StringComparison.OrdinalIgnoreCase) ? 7 : 0;
            if (prefix == 0) continue;
            int end = start + prefix;
            while (end < span.Length && !StopsToken(span[end])) end++;
            cursor = end;
            var token = TrimSuffix(span[start..end]);
            if (token.Length <= prefix || token.Length > MaximumAddress || !Validate(token, prefix, out Uri? parsed)) continue;
            string address = (prefix == 8 ? "https://" : "http://") + token[prefix..].ToString();
            if (reported.Add(address)) links.Add(new(address, parsed!));
        }
        return links;
    }

    static bool BlocksBoundary(char c) => char.IsAsciiLetterOrDigit(c) || "._%+:/\\-".Contains(c);
    static bool StopsToken(char c) => c is ' ' or '\n' or '\r' or '<' or '>' or '"' or '\'' or (char)96;

    static ReadOnlySpan<char> TrimSuffix(ReadOnlySpan<char> token)
    {
        int parens = 0, square = 0, curly = 0;
        foreach (char c in token)
        {
            switch (c)
            {
                case '(': parens++; break;
                case ')': parens--; break;
                case '[': square++; break;
                case ']': square--; break;
                case '{': curly++; break;
                case '}': curly--; break;
            }
        }
        while (!token.IsEmpty)
        {
            char end = token[^1];
            if (end is '.' or ',' or ';' or '!') token = token[..^1];
            else if (end == ')' && parens < 0) { token = token[..^1]; parens++; }
            else if (end == ']' && square < 0) { token = token[..^1]; square++; }
            else if (end == '}' && curly < 0) { token = token[..^1]; curly++; }
            else break;
        }
        return token;
    }

    static bool Validate(ReadOnlySpan<char> token, int prefix, out Uri? parsed)
    {
        parsed = null;
        for (int i = prefix; i < token.Length; i++)
        {
            char c = token[i];
            if (c is <= (char)32 or >= (char)127 or '\\') return false;
            if (c != '%') continue;
            if (i + 2 >= token.Length) return false;
            int high = Hex(token[i + 1]), low = Hex(token[i + 2]);
            if (high < 0 || low < 0 || (high * 16 + low) is < 32 or 0x7f or 0x5c) return false;
            i += 2;
        }
        var afterPrefix = token[prefix..];
        int stop = afterPrefix.IndexOfAny('/', '?', '#');
        var authority = stop < 0 ? afterPrefix : afterPrefix[..stop];
        if (!ValidAuthority(authority)) return false;
        return Uri.TryCreate(token.ToString(), UriKind.Absolute, out parsed) &&
            parsed.IsWellFormedOriginalString() && parsed.Scheme is "http" or "https" &&
            parsed.UserInfo.Length == 0 && parsed.Host.Length != 0;
    }

    static bool ValidAuthority(ReadOnlySpan<char> authority)
    {
        if (authority.IsEmpty || authority.Contains('@')) return false;
        if (authority[0] == '[')
        {
            int bracket = authority.IndexOf(']');
            if (bracket < 2 || authority[..bracket].Contains('%') ||
                !IPAddress.TryParse(authority[1..bracket], out var ip) || ip.AddressFamily != AddressFamily.InterNetworkV6)
                return false;
            return ValidPort(authority[(bracket + 1)..]);
        }
        int colon = authority.IndexOf(':');
        var hostname = colon < 0 ? authority : authority[..colon];
        if (colon >= 0 && !ValidPort(authority[colon..])) return false;
        if (hostname.IsEmpty || hostname.Length > 253) return false;
        if (hostname[^1] == '.') hostname = hostname[..^1];
        if (hostname.IsEmpty) return false;
        bool allNumeric = true, canonicalIpv4 = true;
        int labels = 0;
        while (!hostname.IsEmpty)
        {
            int dot = hostname.IndexOf('.');
            var label = dot < 0 ? hostname : hostname[..dot];
            if (label.Length is < 1 or > 63 || !char.IsAsciiLetterOrDigit(label[0]) || !char.IsAsciiLetterOrDigit(label[^1]))
                return false;
            foreach (char c in label) if (!char.IsAsciiLetterOrDigit(c) && c != '-') return false;
            // System.Uri and browsers also accept some shortened, octal and hex IPv4 forms.
            // Treat a fully numeric hostname as IPv4, but only offer the canonical spelling.
            if (allNumeric)
            {
                allNumeric = NumericHostLabel(label);
                canonicalIpv4 &= (label.Length == 1 || label[0] != '0') &&
                    byte.TryParse(label, NumberStyles.None, CultureInfo.InvariantCulture, out _);
            }
            labels++;
            if (dot < 0) return !allNumeric || (labels == 4 && canonicalIpv4);
            hostname = hostname[(dot + 1)..];
        }
        return false;
    }

    static bool NumericHostLabel(ReadOnlySpan<char> label)
    {
        if (label.Length > 2 && label[0] == '0' && label[1] is 'x' or 'X')
        {
            foreach (char c in label[2..]) if (Hex(c) < 0) return false;
            return true;
        }
        foreach (char c in label) if (!char.IsAsciiDigit(c)) return false;
        return true;
    }

    static bool ValidPort(ReadOnlySpan<char> suffix) =>
        suffix.IsEmpty || (suffix[0] == ':' && ushort.TryParse(suffix[1..], NumberStyles.None,
            CultureInfo.InvariantCulture, out ushort port) && port != 0);

    static int Hex(char c) => c is >= '0' and <= '9' ? c - '0' :
        c is >= 'A' and <= 'F' ? c - 'A' + 10 : c is >= 'a' and <= 'f' ? c - 'a' + 10 : -1;
}