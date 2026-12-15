package io.buferturn.app

import android.content.ContentProvider
import android.content.ContentValues
import android.database.Cursor
import android.database.MatrixCursor
import android.net.Uri
import android.os.ParcelFileDescriptor
import android.provider.OpenableColumns
import java.io.File
import java.io.FileNotFoundException

/** Private provider grants only the one verified APK to Android Package Installer. */
class UpdateApkProvider : ContentProvider() {
    override fun onCreate() = true

    private fun item(uri: Uri): File {
        val owner = context ?: throw FileNotFoundException()
        val name = uri.pathSegments.singleOrNull() ?: throw FileNotFoundException()
        if (uri.scheme != "content" || uri.authority != owner.packageName + ".update" ||
            uri.query != null || uri.fragment != null || !UpdateApk.nameFormat.matches(name)) throw FileNotFoundException()
        val root = UpdateApk.cache(owner).canonicalFile
        val file = File(root, name).canonicalFile
        if (!file.isFile || file.parentFile != root) throw FileNotFoundException()
        return file
    }

    override fun getType(uri: Uri): String? = try {
        item(uri)
        "application/vnd.android.package-archive"
    } catch (_: FileNotFoundException) { null }

    override fun query(uri: Uri, projection: Array<out String>?, selection: String?, args: Array<out String>?, sort: String?): Cursor? {
        val file = try { item(uri) } catch (_: FileNotFoundException) { return null }
        val columns = projection ?: arrayOf(OpenableColumns.DISPLAY_NAME, OpenableColumns.SIZE)
        return MatrixCursor(columns, 1).apply {
            newRow().also { row ->
                for (key in columns) row.add(when (key) {
                    OpenableColumns.DISPLAY_NAME -> "BuferTURN-update.apk"
                    OpenableColumns.SIZE -> file.length()
                    else -> null
                })
            }
        }
    }

    override fun openFile(uri: Uri, mode: String): ParcelFileDescriptor {
        if (mode != "r") throw FileNotFoundException()
        return ParcelFileDescriptor.open(item(uri), ParcelFileDescriptor.MODE_READ_ONLY)
    }

    override fun insert(uri: Uri, values: ContentValues?): Uri? = throw UnsupportedOperationException()
    override fun update(uri: Uri, values: ContentValues?, selection: String?, args: Array<out String>?) = throw UnsupportedOperationException()
    override fun delete(uri: Uri, selection: String?, args: Array<out String>?) = throw UnsupportedOperationException()
}
