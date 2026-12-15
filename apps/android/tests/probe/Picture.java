package io.buferturn.probe;

import android.content.ContentProvider;
import android.content.ContentValues;
import android.database.Cursor;
import android.graphics.Bitmap;
import android.net.Uri;
import android.os.ParcelFileDescriptor;
import java.io.FileNotFoundException;
import java.io.OutputStream;

/** Tiny generated PNG, readable only via the single granted URI. */
public final class Picture extends ContentProvider {
    static final int RED = 0xffff5048, MINT = 0xff8adbaa;
    public boolean onCreate() { return true; }
    public String getType(Uri uri) { return "image/png"; }
    public ParcelFileDescriptor openFile(Uri uri,String mode) throws FileNotFoundException {
        if (!"r".equals(mode) || !"/checker".equals(uri.getPath())) throw new FileNotFoundException();
        return openPipeHelper(uri,"image/png",null,null,(fd,u,t,opts,arg) -> {
            try (OutputStream out = new ParcelFileDescriptor.AutoCloseOutputStream(fd)) {
                Bitmap b = Bitmap.createBitmap(3,2,Bitmap.Config.ARGB_8888);
                b.eraseColor(RED);
                b.setPixel(2,1,MINT);
                b.compress(Bitmap.CompressFormat.PNG,100,out);
                b.recycle();
            } catch (Exception ignored) {}
        });
    }
    public Cursor query(Uri uri,String[] projection,String selection,String[] args,String order) { return null; }
    public Uri insert(Uri uri,ContentValues values) { throw new UnsupportedOperationException(); }
    public int update(Uri uri,ContentValues values,String sel,String[] args) { throw new UnsupportedOperationException(); }
    public int delete(Uri uri,String sel,String[] args) { throw new UnsupportedOperationException(); }
}
