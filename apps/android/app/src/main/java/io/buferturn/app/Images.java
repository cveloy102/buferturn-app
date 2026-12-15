package io.buferturn.app;

import static io.buferturn.app.Wire.*;

import android.content.ContentResolver;
import android.graphics.Bitmap;
import android.graphics.BitmapFactory;
import android.net.Uri;
import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;

final class Images {
    /** Reject compressed image bombs before allocating pixels. Normalize uploads to PNG. */
    static Bitmap decode(byte[] input, boolean pngOnly, int previewWidth) throws IOException {
        BitmapFactory.Options opts = new BitmapFactory.Options();
        opts.inJustDecodeBounds = true;
        BitmapFactory.decodeByteArray(input,0,input.length,opts);
        if (opts.outWidth <= 0 || opts.outHeight <= 0 || opts.outWidth > 8192 || opts.outHeight > 8192 ||
                (long)opts.outWidth * opts.outHeight > 12_500_000 ||
                (pngOnly && !"image/png".equals(opts.outMimeType))) throw new IOException();
        opts.inJustDecodeBounds = false;
        if (previewWidth > 0) {
            opts.inSampleSize = 1;
            while (Math.max(opts.outWidth,opts.outHeight) / opts.inSampleSize > previewWidth)
                opts.inSampleSize *= 2;
        }
        Bitmap b = BitmapFactory.decodeByteArray(input,0,input.length,opts);
        if (b == null) throw new IOException();
        return b;
    }

    static Payload load(ContentResolver resolver, Uri uri) throws Exception {
        if (uri == null || !"content".equals(uri.getScheme())) throw new IOException();
        byte[] input;
        try (InputStream in = resolver.openInputStream(uri)) { input = read(in,MAX); }
        Bitmap image = decode(input,false,0);
        try {
            ByteArrayOutputStream data = new ByteArrayOutputStream();
            OutputStream capped = new OutputStream() {
                public void write(int v) throws IOException {
                    if (data.size() >= MAX) throw new IOException();
                    data.write(v);
                }
                public void write(byte[] b, int offset, int len) throws IOException {
                    if (len > MAX - data.size()) throw new IOException();
                    data.write(b, offset, len);
                }
            };
            if (!image.compress(Bitmap.CompressFormat.PNG,100,capped)) throw new IOException();
            return new Payload(PNG,data.toByteArray());
        } finally { image.recycle(); }
    }
}
