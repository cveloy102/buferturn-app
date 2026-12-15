package io.buferturn.probe;

import android.app.Activity;
import android.content.ClipData;
import android.content.ClipboardManager;
import android.content.Intent;
import android.graphics.Bitmap;
import android.graphics.BitmapFactory;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.os.PersistableBundle;
import android.widget.TextView;
import java.io.InputStream;

/**
 * Test-only second app installed on an ephemeral, blank AOSP emulator. No logs,
 * no persistence, no network. Only pass/fail for two hard-coded synthetic values.
 * Never included in the BuferTURN APK or in downloadable artifacts.
 */
public final class Probe extends Activity {
    private static final String MARKER = "BTProbeWarmSynthetic";
    private static final String PRIVATE = "android.content.extra.IS_SENSITIVE";
    private TextView result;
    private boolean attempted;

    @Override public void onCreate(Bundle state) {
        super.onCreate(state);
        result = new TextView(this);
        result.setText("Waiting for focus");
        result.setTextSize(20);
        setContentView(result);
    }

    @Override public void onWindowFocusChanged(boolean focused) {
        super.onWindowFocusChanged(focused);
        if (!focused || attempted) return;
        attempted = true;
        if (!("ranchu".equals(Build.HARDWARE) || "goldfish".equals(Build.HARDWARE))) {
            result.setText("Emulator required");
            return;
        }
        try {
            String target=getIntent().getStringExtra("target");
            if (target == null) target = "io.buferturn.app";
            if (!("io.buferturn.app".equals(target) || "io.buferturn.app.qa".equals(target))) {
                result.setText("FAIL");
                return;
            }
            String mode = getIntent().getStringExtra("mode");
            if ("SHARE_PNG".equals(mode)) {
                Uri source = Uri.parse("content://io.buferturn.probe.picture/checker");
                Intent send = new Intent(Intent.ACTION_SEND)
                        .setClassName(target,"io.buferturn.app.MainActivity")
                        .setType("image/png")
                        .putExtra(Intent.EXTRA_STREAM,source)
                        .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION);
                send.setClipData(ClipData.newUri(getContentResolver(),"Test image",source));
                startActivity(send);
                return;
            }
            if ("SHARE_PRIVATE".equals(mode)) {
                ClipData item = ClipData.newPlainText("Synthetic","BTQA-Private-NeverSent");
                flag(item);
                Intent send = new Intent(Intent.ACTION_SEND)
                        .setClassName(target,"io.buferturn.app.MainActivity")
                        .setType("text/plain").putExtra(Intent.EXTRA_TEXT,"BTQA-Private-NeverSent");
                send.setClipData(item);
                startActivity(send);
                return;
            }
            if (test(mode, target)) { result.setText("PASS " + mode); return; }
        } catch (Exception ignored) { /* no diagnostics containing clipboard data */ }
        result.setText("FAIL");
    }

    private void flag(ClipData item) {
        PersistableBundle extras = new PersistableBundle();
        extras.putBoolean(PRIVATE,true);
        item.getDescription().setExtras(extras);
    }
    private boolean test(String mode, String target) throws Exception {
        ClipboardManager system = getSystemService(ClipboardManager.class);
        if ("WRITE_TEXT".equals(mode) || "WRITE_PRIVATE".equals(mode)) {
            ClipData item = ClipData.newPlainText("Synthetic","BTProbeLocalSynthetic");
            if ("WRITE_PRIVATE".equals(mode)) flag(item);
            system.setPrimaryClip(item);
            return true;
        }
        if ("WRITE_PNG".equals(mode)) {
            Uri source = Uri.parse("content://io.buferturn.probe.picture/checker");
            system.setPrimaryClip(ClipData.newUri(getContentResolver(),"Test image",source));
            return true;
        }
        if (!"READ_TEXT".equals(mode) && !"READ_PNG".equals(mode) && !"READ_FEED_TEXT".equals(mode)
                && !"READ_PEER_PNG".equals(mode)) return false;
        ClipData item = system.getPrimaryClip();
        if (item == null || item.getItemCount() != 1 || item.getDescription().getExtras() == null ||
                !item.getDescription().getExtras().getBoolean(PRIVATE,false)) return false;
        if ("READ_TEXT".equals(mode)) return MARKER.equals(item.getItemAt(0).getText().toString());
        if ("READ_FEED_TEXT".equals(mode)) return "BTQA-Omsk-latest-151226".equals(item.getItemAt(0).getText().toString());
        Uri uri = item.getItemAt(0).getUri();
        if (uri == null || !(target + ".clip").equals(uri.getAuthority()) ||
                !"image/png".equals(getContentResolver().getType(uri))) return false;
        try (InputStream input = getContentResolver().openInputStream(uri)) {
            Bitmap image = BitmapFactory.decodeStream(input);
            if ("READ_PEER_PNG".equals(mode)) {
                if (image == null || image.getWidth() != 96 || image.getHeight() != 64) return false;
                for (int y=0;y<64;y++)
                    for (int x=0;x<96;x++)
                        if (image.getPixel(x,y) != (((x/16+y/16)%2 == 0) ? 0xff134d7d : 0xfff9b738)) return false;
                return true;
            }
            return image != null && image.getWidth() == 3 && image.getHeight() == 2 &&
                   image.getPixel(0,0) == Picture.RED && image.getPixel(2,1) == Picture.MINT;
        }
    }
}
