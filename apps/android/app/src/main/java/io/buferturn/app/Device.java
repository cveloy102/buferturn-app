package io.buferturn.app;

import static io.buferturn.app.Wire.*;

import android.content.Context;
import android.security.keystore.KeyGenParameterSpec;
import android.security.keystore.KeyProperties;
import android.util.JsonReader;
import android.util.JsonToken;
import java.io.ByteArrayInputStream;
import java.io.File;
import java.io.IOException;
import java.io.InputStreamReader;
import java.nio.charset.StandardCharsets;
import java.security.KeyStore;
import java.util.ArrayList;
import java.util.HashSet;
import java.util.List;
import java.util.Set;
import javax.crypto.KeyGenerator;
import javax.crypto.SecretKey;

final class Device {
    private static final String ALIAS = "buferturn.vault.1";

    static Vault vault(Context context) throws Exception {
        return vault(context, "clips", TTL);
    }
    static Vault clipboardVault(Context context) throws Exception {
        // Explicit clipboard exports are not local history; keep them encrypted for at most 10 min.
        return vault(context, "clipboard-export", 10 * 60 * 1000L);
    }
    private static synchronized Vault vault(Context context, String directory, long retention) throws Exception {
        KeyStore store = KeyStore.getInstance("AndroidKeyStore");
        store.load(null);
        SecretKey key = (SecretKey) store.getKey(ALIAS,null);
        if (key == null) {
            KeyGenerator gen = KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, "AndroidKeyStore");
            gen.init(new KeyGenParameterSpec.Builder(ALIAS,
                    KeyProperties.PURPOSE_ENCRYPT | KeyProperties.PURPOSE_DECRYPT)
                    .setBlockModes(KeyProperties.BLOCK_MODE_GCM)
                    .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
                    .setKeySize(256).build());
            key = gen.generateKey();
        }
        return new Vault(new File(context.getNoBackupFilesDir(), directory), key, retention);
    }

    static List<Item> snapshot(byte[] json, long now) throws IOException {
        Set<String> seen = new HashSet<>();
        List<Item> result = new ArrayList<>();
        int total = 0;
        try (JsonReader r = new JsonReader(new InputStreamReader(new ByteArrayInputStream(json),
                StandardCharsets.UTF_8.newDecoder()))) {
            r.beginObject();
            if (!"items".equals(r.nextName())) throw new IOException();
            r.beginArray();
            while (r.hasNext()) {
                r.beginObject();
                String id = null;
                long created = 0;
                int size = 0;
                Set<String> fields = new HashSet<>();
                while (r.hasNext()) {
                    String name = r.nextName();
                    if (!fields.add(name)) throw new IOException();
                    if ("id".equals(name) && r.peek() == JsonToken.STRING) id = r.nextString();
                    else if ("createdAt".equals(name) && r.peek() == JsonToken.NUMBER) created = r.nextLong();
                    else if ("size".equals(name) && r.peek() == JsonToken.NUMBER) size = r.nextInt();
                    else throw new IOException();
                }
                r.endObject();
                Item item = new Item(id,created,size,0);
                if (!seen.add(id) || seen.size() > COUNT || (total += size) > QUOTA)
                    throw new IOException();
                if (created > now - TTL) result.add(item);
            }
            r.endArray();
            r.endObject();
            if (r.peek() != JsonToken.END_DOCUMENT) throw new IOException();
        }
        return result;
    }
}
