using System.Security.Cryptography;
using System.Text;

namespace BuferTurn;

// The entire snapshot, including the pairing secret, is DPAPI-protected before it touches disk.
internal sealed class Vault(string folder)
{
    const int MaxFile = History.BytesLimit + 128 * 1024;
    readonly string file = Path.Combine(folder, "history.dpapi");
    const DataProtectionScope Scope = DataProtectionScope.CurrentUser;

    public void Save(Pairing? pairing, History local, bool paused = false, PendingDevice? pending = null)
    {
        if (pairing is { IsDevice: false }) throw new InvalidDataException();
        if (pairing == null && pending == null && local.Items.Count == 0 && !paused)
        {
            try { File.Delete(file); }
            catch (DirectoryNotFoundException) { }
            return;
        }

        using var buffer = new MemoryStream(local.Items.Sum(entry => entry.Clip.Size) + 32 * 1024);
        using var writer = new BinaryWriter(buffer, Encoding.UTF8, true);
        writer.Write(2); // device-scoped auth, pending activation and persistent pause
        writer.Write(pairing?.Server ?? "");
        writer.Write(pairing?.Code ?? "");
        writer.Write(paused);
        writer.Write(pending?.Device.Server ?? "");
        writer.Write(pending?.Device.Code ?? "");
        writer.Write(pending?.InviteFingerprint ?? "");
        writer.Write(local.Items.Count);
        foreach (var entry in local.Items)
        {
            writer.Write(entry.Id.ToByteArray());
            writer.Write(entry.Created.ToUnixTimeMilliseconds());
            writer.Write((byte)entry.Clip.Kind);
            writer.Write(entry.Clip.Bytes.Length);
            writer.Write(entry.Clip.Bytes);
        }
        writer.Flush();
        var clear = buffer.ToArray();
        byte[] encrypted;
        try { encrypted = ProtectedData.Protect(clear, null, Scope); }
        finally
        {
            CryptographicOperations.ZeroMemory(clear);
            CryptographicOperations.ZeroMemory(buffer.GetBuffer());
        }

        Directory.CreateDirectory(folder);
        var tmp = file + ".new";
        try
        {
            using (var output = new FileStream(tmp, FileMode.CreateNew, FileAccess.Write, FileShare.None))
            {
                output.Write(encrypted);
                output.Flush(flushToDisk: true);
            }
            File.Move(tmp, file, overwrite: true);
        }
        finally { if (File.Exists(tmp)) File.Delete(tmp); }
    }

    public (Pairing? Pairing, History Local, bool Paused, PendingDevice? Pending) Load()
    {
        var local = new History();
        // A crash before replacement must leave the previous committed file authoritative.
        // Fail closed on access errors: an unreadable vault is not an empty vault.
        byte[] encrypted;
        try
        {
            File.Delete(file + ".new");
            using var input = File.OpenRead(file);
            if (input.Length is <= 0 or > MaxFile) throw new InvalidDataException();
            encrypted = new byte[(int)input.Length];
            input.ReadExactly(encrypted);
        }
        catch (FileNotFoundException) { return (null, local, false, null); }
        catch (DirectoryNotFoundException) { return (null, local, false, null); }

        var clear = ProtectedData.Unprotect(encrypted, null, Scope);
        try
        {
            using var stream = new MemoryStream(clear, writable: false);
            using var reader = new BinaryReader(stream, Encoding.UTF8);
            var version = reader.ReadInt32();
            if (version is not (1 or 2)) throw new InvalidDataException();
            var server = reader.ReadString();
            var code = reader.ReadString();
            if (server.Length == 0 && code.Length != 0) throw new InvalidDataException();
            // A legacy shared credential must never go back on the wire. Retain the
            // history, and require a new invitation for this device.
            var pairing = version == 1 || server.Length == 0 ? null : new Pairing(server, code);
            if (pairing is { IsDevice: false }) throw new InvalidDataException();
            var paused = version == 2 && reader.ReadBoolean();
            PendingDevice? pending = null;
            if (version == 2)
            {
                var address = reader.ReadString();
                var credential = reader.ReadString();
                var fingerprint = reader.ReadString();
                if (address.Length != 0)
                    pending = new PendingDevice(new Pairing(address, credential), fingerprint);
                else if (credential.Length != 0 || fingerprint.Length != 0) throw new InvalidDataException();
            }
            var count = reader.ReadInt32();
            if (count is < 0 or > History.CountLimit) throw new InvalidDataException();
            var entries = new List<Entry>();
            for (int i = 0; i < count; ++i)
            {
                var id = new Guid(reader.ReadBytes(16));
                var created = DateTimeOffset.FromUnixTimeMilliseconds(reader.ReadInt64());
                var kind = (ClipType)reader.ReadByte();
                var size = reader.ReadInt32();
                if (size is <= 0 or > Clip.Limit || size > stream.Length - stream.Position)
                    throw new InvalidDataException();
                var clip = new Clip(kind, reader.ReadBytes(size));
                if (!clip.ContainsCredential) entries.Add(new(id, created, clip));
            }
            if (stream.Position != stream.Length) throw new InvalidDataException();
            var now = DateTimeOffset.UtcNow;
            for (int i = entries.Count - 1; i >= 0; --i) local.Add(entries[i], now);
            if (local.Items.Count != count || version == 1) Save(pairing, local, paused, pending);
            return (pairing, local, paused, pending);
        }
        finally { CryptographicOperations.ZeroMemory(clear); }
    }
}
