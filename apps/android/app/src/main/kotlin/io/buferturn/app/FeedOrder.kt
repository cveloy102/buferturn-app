package io.buferturn.app

import io.buferturn.app.Wire.COUNT
import io.buferturn.app.Wire.Item
import io.buferturn.app.Wire.QUOTA
import io.buferturn.app.Wire.TTL

internal fun sharedFeed(items: List<Item>, now: Long): List<Item> {
    var bytes = 0
    return items.asSequence()
        .filter { it.createdAt > now - TTL }
        // Keep relay insertion order when timestamps tie. UUID order is arbitrary.
        .sortedByDescending { it.createdAt }
        .take(COUNT)
        .takeWhile { bytes += it.size; bytes <= QUOTA }
        .toList()
}

internal fun sameEntry(a: Item, b: Item): Boolean =
    a.id == b.id && a.createdAt == b.createdAt && a.size == b.size

internal fun sameFeed(a: List<Item>, b: List<Item>): Boolean =
    a.size == b.size && a.indices.all { sameEntry(a[it], b[it]) }

// Only observed, authenticated payload bytes count. Metadata, captions and thumbnails are
// never used as identity, and this projection does not trigger a fetch or mutate the relay.
internal fun payloadKey(kind: Int, bytes: ByteArray): String = kind.toString() + ":" + UpdateWire.sha256(bytes)

internal fun visibleFeed(items: List<Item>, key: (Item) -> String?): List<Item> {
    val seen = HashSet<String>()
    return items.filter { item -> key(item)?.let { seen.add(it) } ?: true }
}
