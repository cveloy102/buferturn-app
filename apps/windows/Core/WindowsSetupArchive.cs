using System.Buffers.Binary;
using System.IO.Compression;

namespace BuferTurn.Updates;

public sealed partial class WindowsSetupEngine
{
    static List<string> ValidateSlotFiles(string folder)
    {
        UpdatePaths.CheckPath(folder);
        List<string> result = [];
        foreach (string item in Directory.EnumerateFileSystemEntries(folder))
        {
            UpdatePaths.CheckPath(item);
            var name = Path.GetFileName(item);
            if (Directory.Exists(item))
            {
                if (name != "licenses") throw Failure("unknown-install-path");
                foreach (string license in Directory.EnumerateFileSystemEntries(item))
                {
                    UpdatePaths.RequireRegular(license);
                    if (!AllowedLicense(Path.GetFileName(license))) throw Failure("unknown-install-path");
                    result.Add(license);
                }
            }
            else
            {
                if (name is not ("BuferTURN.exe" or "START.txt" or "installed.json")) throw Failure("unknown-install-path");
                UpdatePaths.RequireRegular(item);
                result.Add(item);
            }
        }
        return result;
    }

    static bool AllowedLicense(string leaf) => leaf is { Length: > 4 and <= 80 } &&
        leaf.EndsWith(".txt", StringComparison.Ordinal) &&
        leaf.All(c => char.IsAsciiLetterOrDigit(c) || c is '-' or '_' or '.');

    static void Extract(Stream bundle, string folder, IProgress<int>? progress, CancellationToken token)
    {
        using var zip = new ZipArchive(bundle, ZipArchiveMode.Read, leaveOpen: true);
        if (zip.Entries.Count is < 1 or > 30) throw Failure("invalid-package");
        var allowed = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
        long total = 0;
        foreach (var file in zip.Entries)
        {
            string name = file.FullName;
            bool root = name is "BuferTURN.exe" or "START.txt";
            bool license = name.StartsWith("licenses/", StringComparison.Ordinal) && AllowedLicense(name[9..]);
            if (!(root || license) || !allowed.Add(name) || file.Length < 1 ||
                file.Length > (name == "BuferTURN.exe" ? WindowsManifest.MaxPayload : 1024 * 1024) ||
                total + file.Length > WindowsManifest.MaxPayload) throw Failure("invalid-package-entry");
            total += file.Length;
        }
        if (!allowed.Contains("BuferTURN.exe")) throw Failure("missing-program");
        long done = 0;
        byte[] buffer = new byte[64 * 1024];
        foreach (var file in zip.Entries)
        {
            token.ThrowIfCancellationRequested();
            string path = Path.Combine(folder, file.FullName);
            UpdatePaths.CheckPath(path);
            Directory.CreateDirectory(Path.GetDirectoryName(path)!);
            UpdatePaths.CheckPath(path);
            using var input = file.Open();
            using var output = new FileStream(path, FileMode.CreateNew, FileAccess.Write, FileShare.None);
            long actual = 0;
            int last = -1;
            while (input.Read(buffer, 0, buffer.Length) is int read && read > 0)
            {
                token.ThrowIfCancellationRequested();
                actual += read;
                if (actual > file.Length) throw Failure("invalid-package-size");
                output.Write(buffer, 0, read);
                int pct = (int)((done + actual) * 82 / total);
                if (pct != last) { last = pct; progress?.Report(pct); }
            }
            if (actual != file.Length) throw Failure("invalid-package-size");
            done += actual;
            output.Flush(flushToDisk: true);
        }
    }

    internal static void ValidateX64(Stream file)
    {
        if (file.Length < 128) throw Failure("invalid-program-format");
        Span<byte> bytes = stackalloc byte[64];
        file.ReadExactly(bytes);
        if (!bytes[..2].SequenceEqual("MZ"u8)) throw Failure("invalid-program-format");
        int position = BinaryPrimitives.ReadInt32LittleEndian(bytes[60..]);
        if (position < 64 || position > file.Length - 6 || position > 1024 * 1024) throw Failure("invalid-program-format");
        file.Position = position;
        file.ReadExactly(bytes[..6]);
        if (!bytes[..4].SequenceEqual("PE\0\0"u8) || BinaryPrimitives.ReadUInt16LittleEndian(bytes[4..]) != 0x8664)
            throw Failure("wrong-program-architecture");
    }
}