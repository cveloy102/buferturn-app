package io.buferturn.app;

import static java.nio.charset.StandardCharsets.UTF_8;
import static io.buferturn.app.Wire.*;

import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.IOException;
import java.nio.file.Files;
import java.nio.file.StandardCopyOption;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.List;
import java.util.UUID;
import javax.crypto.SecretKey;

/**
 * One encrypted record per item under noBackupFilesDir. The filename contains only
 * creation time, media kind and UUID. Authenticate that metadata as local AAD.
 * Access serialized on the app's single IO worker (provider reads only).
 */
final class Vault {
    private final File dir;
    private final SecretKey key;
    private final long retention;
    private static final String SETTINGS = "pair.bin", PENDING = "pending.bin";
    private static final String JOIN = "join.bin", PAUSE = "paused";

    Vault(File path, SecretKey deviceKey) throws IOException {
        this(path,deviceKey,TTL);
    }
    Vault(File path, SecretKey deviceKey,long retention) throws IOException {
        if (retention <= 0 || retention > TTL) throw new IllegalArgumentException();
        this.retention = retention;
        dir = path;
        key = deviceKey;
        if (!dir.isDirectory() && !dir.mkdirs() && !dir.isDirectory()) throw new IOException();
    }

    Vault feedCache() throws IOException {
        return new Vault(new File(dir, "shared-feed"), key);
    }

    void pruneCache(java.util.Set<String> keep) throws IOException {
        File[] files = dir.listFiles();
        if (files == null) throw new IOException();
        for (File file : files) {
            if (!keep.contains(file.getName())) Files.deleteIfExists(file.toPath());
        }
    }

    boolean paused() {
        // Fail closed on an unreadable marker; the marker contains no clipboard data.
        return !Files.notExists(new File(dir,PAUSE).toPath());
    }
    void setPaused(boolean pause) throws IOException {
        File file = new File(dir,PAUSE);
        if (!pause) Files.deleteIfExists(file.toPath());
        else if (!file.createNewFile() && !file.exists()) throw new IOException();
    }
    /** Persist D atomically before trying the one-use invite. If the reply is
     * lost, a manual retry with the same invitation uses the original device
     * digest (204) instead of erroneously consuming a second invitation. */
    Enrollment stage(Enrollment next) throws Exception {
        if (paused()) throw new IOException("Paused");
        File staging = new File(dir,JOIN);
        if (staging.isFile() && staging.length() > 28 && staging.length() <= 2048) {
            try {
                String[] values = new String(load(JOIN,2048),UTF_8).split("\n",-1);
                if (values.length == 3 && next.device.base.equals(values[0]) &&
                        next.retryDigest.equals(values[1])) return next.resume(values[2]);
            } catch (javax.crypto.BadPaddingException | IllegalArgumentException corrupt) {
                // A damaged retry receipt must not lock a user out forever.
                // Only an explicit fresh onboarding action may replace it.
            }
        }
        write(JOIN,(next.device.base + "\n" + next.retryDigest + "\n" + next.deviceCode).getBytes(UTF_8));
        return next;
    }
    void endStage() throws IOException {
        Files.deleteIfExists(new File(dir,JOIN).toPath());
    }
    void pair(String base, String code) throws Exception {
        if (paused()) throw new IOException("Paused");
        Pair config = new Pair(base, code);
        write(SETTINGS, (config.base + "\n" + code).getBytes(UTF_8));
        endStage();
    }
    void disconnect() throws IOException {
        Files.deleteIfExists(new File(dir,SETTINGS).toPath());
        endStage();
    }
    Pair config() throws Exception {
        if (!new File(dir,SETTINGS).isFile()) return null;
        String[] parts = new String(load(SETTINGS,2048),UTF_8).split("\n", -1);
        if (parts.length != 2) throw new IOException();
        return new Pair(parts[0], parts[1]);
    }

    private static String name(Item item) {
        return item.createdAt + "_" + item.kind + "_" + item.id + ".clip";
    }

    void write(String name, byte[] data) throws Exception {
        File tmp = new File(dir,PENDING);
        try {
            try (FileOutputStream stream = new FileOutputStream(tmp)) {
                stream.write(seal(key,"bt-local/" + name,data));
                stream.getFD().sync();
            }
            Files.move(tmp.toPath(), new File(dir,name).toPath(),
                    StandardCopyOption.ATOMIC_MOVE, StandardCopyOption.REPLACE_EXISTING);
        } finally {
            Files.deleteIfExists(tmp.toPath());
        }
    }

    byte[] load(String name, int max) throws Exception {
        try (FileInputStream in = new FileInputStream(new File(dir,name))) {
            return open(key, "bt-local/" + name, read(in,max));
        }
    }

    // Only the serialized UI worker calls list/clear/write. Provider reads never
    // remove a pending file being prepared by another thread.
    void clear() throws IOException {
        Files.deleteIfExists(new File(dir,PENDING).toPath());
        File[] files = dir.listFiles((d, n) -> n.endsWith(".clip"));
        if (files == null) throw new IOException();
        for (File file : files) Files.deleteIfExists(file.toPath());
    }

    List<Item> list(long now) throws IOException {
        // A killed process may leave a partial, encrypted staging file. Never
        // mistake it for a committed record or retain it after clearing history.
        Files.deleteIfExists(new File(dir,PENDING).toPath());
        File[] files = dir.listFiles((d, n) -> n.endsWith(".clip"));
        if (files == null) throw new IOException();
        List<Item> candidates = new ArrayList<>();
        for (File file : files) {
            String[] p = file.getName().replaceFirst("\\.clip$","").split("_");
            try {
                if (p.length != 3 || file.length() > MAX + OVERHEAD) throw new IllegalArgumentException();
                Item item = new Item(p[2],Long.parseLong(p[0]),(int)file.length(),Integer.parseInt(p[1]));
                if ((item.kind != PNG && item.kind != TEXT) || !name(item).equals(file.getName()))
                    throw new IllegalArgumentException();
                candidates.add(item);
            } catch (IllegalArgumentException malformed) {
                Files.deleteIfExists(file.toPath());
            }
        }
        candidates.sort(Comparator.comparingLong((Item i) -> i.createdAt).reversed().thenComparing(i -> i.id));
        int total = 0;
        List<Item> result = new ArrayList<>();
        for (Item item : candidates) {
            if (item.createdAt <= now - retention || item.createdAt > now + 60_000 ||
                    result.size() >= COUNT || (total += item.size) > QUOTA) {
                remove(item);
            } else result.add(item);
        }
        return result;
    }

    Item add(Payload data, long now) throws Exception {
        if (paused()) throw new IOException("Paused");
        Item item = new Item(UUID.randomUUID().toString(), now, data.bytes.length + OVERHEAD, data.kind);
        write(name(item),data.encode());
        list(now);
        return item;
    }

    Payload get(Item item, long now) throws Exception {
        if (item.createdAt <= now - retention || item.createdAt > now + 60_000) throw new IOException("Expired");
        Payload payload = Payload.parse(load(name(item), MAX + OVERHEAD));
        if (payload.kind != item.kind || payload.bytes.length + OVERHEAD != item.size) throw new IOException();
        return payload;
    }
    void remove(Item item) throws IOException {
        Files.deleteIfExists(new File(dir,name(item)).toPath());
    }
}
