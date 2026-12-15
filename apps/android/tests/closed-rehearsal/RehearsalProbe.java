package io.buferturn.app;

import android.app.Activity;
import android.app.Instrumentation;
import android.os.Build;
import android.os.Bundle;
import java.nio.charset.StandardCharsets;
import java.security.SecureRandom;
import java.util.Base64;
import java.util.List;

/** Separate APK signed by the rehearsal certificate, never included in the client. */
public final class RehearsalProbe extends Instrumentation {
    private static final String ID = "io.buferturn.app.rehearsal";
    private static final String BASE = "https://127.0.0.1:1";
    private static final String MARKER = "BuferTURN closed rehearsal synthetic profile";
    private boolean seed;
    @Override public void onCreate(Bundle input) {
        super.onCreate(input);
        seed = input != null && "seed".equals(input.getString("mode"));
        start();
    }

    private static String token() {
        byte[] raw = new byte[32];
        new SecureRandom().nextBytes(raw);
        return Base64.getUrlEncoder().withoutPadding().encodeToString(raw);
    }

    @Override public void onStart() {
        Bundle result = new Bundle();
        try {
            if (!ID.equals(getTargetContext().getPackageName()) ||
                !("ranchu".equals(Build.HARDWARE) || "goldfish".equals(Build.HARDWARE))) {
                throw new IllegalStateException("Unsafe test target");
            }
            Vault vault = Device.vault(getTargetContext());
            long now = System.currentTimeMillis();
            if (seed) {
                if (vault.config() != null || !vault.list(now).isEmpty()) throw new IllegalStateException("not empty");
                vault.pair(BASE, "dt2." + token() + "." + token());
                vault.add(Wire.Payload.text(MARKER), now);
            }
            Wire.Pair pair = vault.config();
            List<Wire.Item> list = vault.list(now);
            if (pair == null || !BASE.equals(pair.base) || list.size() != 1 ||
                !MARKER.equals(new String(vault.get(list.get(0), now).bytes, StandardCharsets.UTF_8))) {
                throw new IllegalStateException("profile mismatch");
            }
            result.putString("stream", seed ? "PASS: seeded synthetic profile" : "PASS: pairing and exact encrypted record persisted");
            finish(Activity.RESULT_OK, result);
        } catch (Exception | LinkageError e) {
            result.putString("stream", "FAIL: " + e.getClass().getSimpleName());
            finish(Activity.RESULT_CANCELED, result);
        }
    }
}
