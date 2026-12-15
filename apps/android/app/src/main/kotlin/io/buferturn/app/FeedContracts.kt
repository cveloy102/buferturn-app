package io.buferturn.app

import android.content.ClipDescription
import android.graphics.Bitmap
import io.buferturn.app.Wire.COUNT
import io.buferturn.app.Wire.Item
import io.buferturn.app.Wire.QUOTA
import io.buferturn.app.Wire.TTL

internal const val FOREGROUND_POLL_MS = 12_000L
internal const val TRANSFER_TTL_MS = 10 * 60 * 1000L
internal const val DIRECT_TEXT_LIMIT = 96_000
internal const val SENSITIVE = "android.content.extra.IS_SENSITIVE"

internal data class FeedPreview(val caption: String, val bitmap: Bitmap? = null, val kind: Int = 0, val links: List<String> = emptyList())

internal fun sensitive(description: ClipDescription?): Boolean =
    description?.extras?.getBoolean(SENSITIVE, false) == true

internal fun sharedFeed(items: List<Item>, now: Long): List<Item> {
    var bytes = 0
    return items.asSequence()
        .filter { it.createdAt > now - TTL }
        .sortedWith(compareByDescending<Item> { it.createdAt }.thenBy { it.id })
        .take(COUNT)
        .takeWhile { bytes += it.size; bytes <= QUOTA }
        .toList()
}

internal fun sameEntry(a: Item, b: Item): Boolean =
    a.id == b.id && a.createdAt == b.createdAt && a.size == b.size

internal fun sameFeed(a: List<Item>, b: List<Item>): Boolean =
    a.size == b.size && a.indices.all { sameEntry(a[it], b[it]) }

internal fun textPreview(text: String): String {
    val clipped = buildString {
        var index = 0
        while (index < text.length && length < 128) {
            val cp = text.codePointAt(index)
            index += Character.charCount(cp)
            when {
                Character.isWhitespace(cp) || Character.isSpaceChar(cp) ->
                    if (isNotEmpty() && last() != ' ') append(' ')
                Character.isISOControl(cp) || cp in 0x202a..0x202e || cp in 0x2066..0x2069 -> Unit
                else -> appendCodePoint(cp)
            }
        }
        if (index < text.length) append('…')
    }.trim()
    return clipped.ifEmpty { "Пробелы" }
}
