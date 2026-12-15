package io.buferturn.app;

import static io.buferturn.app.Wire.*;

import android.content.ContentProvider;
import android.content.ContentValues;
import android.content.Context;
import android.database.Cursor;
import android.database.MatrixCursor;
import android.net.Uri;
import android.os.ParcelFileDescriptor;
import android.provider.OpenableColumns;
import java.io.FileNotFoundException;
import java.io.OutputStream;
import java.util.List;

/**
 * Non-exported. Android grants the pasting app read access to a single content URI.
 * The vault is never exposed as a file tree; pipe decrypted bytes on demand.
 */
public final class ClipProvider extends ContentProvider {
    private static final long GRANT_TTL = 10 * 60 * 1000;

    static String authority(Context context) { return context.getPackageName() + ".clip"; }

    static Uri transferUri(Context context, Item item) {
        return new Uri.Builder().scheme("content").authority(authority(context))
                .appendPath("export").appendPath(item.id).appendPath(Long.toString(item.createdAt))
                .appendPath(Integer.toString(item.size)).appendPath(Integer.toString(item.kind))
                .appendPath(Long.toString(System.currentTimeMillis())).build();
    }

    private Item parse(Uri uri) {
        long now = System.currentTimeMillis();
        List<String> p = uri.getPathSegments();
        if (!authority(getContext()).equals(uri.getAuthority())) throw new IllegalArgumentException();
        if (p.size() == 6 && "export".equals(p.get(0))) p = p.subList(1,6);
        if (p.size() != 5) throw new IllegalArgumentException();
        long issued = Long.parseLong(p.get(4));
        if (issued > now || issued < now - GRANT_TTL) throw new IllegalArgumentException();
        Item item = new Item(p.get(0),Long.parseLong(p.get(1)),Integer.parseInt(p.get(2)),
                Integer.parseInt(p.get(3)));
        if (item.kind != TEXT && item.kind != PNG) throw new IllegalArgumentException();
        return item;
    }

    public boolean onCreate() { return true; }
    public String getType(Uri uri) {
        try { return parse(uri).kind == PNG ? "image/png" : "text/plain"; }
        catch (RuntimeException e) { return null; }
    }
    public Cursor query(Uri uri, String[] projection, String sel, String[] args, String order) {
        Item item;
        try { item = parse(uri); } catch (RuntimeException invalid) { return null; }
        if (projection == null) projection = new String[]{OpenableColumns.DISPLAY_NAME,OpenableColumns.SIZE};
        MatrixCursor cursor = new MatrixCursor(projection,1);
        MatrixCursor.RowBuilder row = cursor.newRow();
        for (String column : projection) {
            if (OpenableColumns.DISPLAY_NAME.equals(column)) row.add(item.kind == PNG ? "clip.png" : "clip.txt");
            else if (OpenableColumns.SIZE.equals(column)) row.add(item.size - OVERHEAD);
            else row.add(null);
        }
        return cursor;
    }

    public ParcelFileDescriptor openFile(Uri uri, String mode) throws FileNotFoundException {
        if (!"r".equals(mode)) throw new FileNotFoundException();
        try {
            Item info = parse(uri);
            return openPipeHelper(uri, getType(uri), null, info, (fd, u, mime, opts, item) -> {
                try (OutputStream out = new ParcelFileDescriptor.AutoCloseOutputStream(fd)) {
                    boolean export = u.getPathSegments().size() == 6;
                    Vault store = export ? Device.clipboardVault(getContext()) : Device.vault(getContext());
                    Payload data = store.get(item,System.currentTimeMillis());
                    out.write(data.bytes);
                } catch (Exception ignore) { /* revoked, deleted or reader closed */ }
            });
        } catch (RuntimeException invalid) { throw new FileNotFoundException(); }
    }
    public Uri insert(Uri uri, ContentValues values) { throw new UnsupportedOperationException(); }
    public int update(Uri uri, ContentValues values, String sel, String[] args) { throw new UnsupportedOperationException(); }
    public int delete(Uri uri, String sel, String[] args) { throw new UnsupportedOperationException(); }
}
