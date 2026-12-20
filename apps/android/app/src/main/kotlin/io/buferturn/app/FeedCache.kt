package io.buferturn.app

import io.buferturn.app.Wire.Item
import io.buferturn.app.Wire.Payload
import io.buferturn.app.Wire.Pair as RelayPair
import java.io.ByteArrayOutputStream
import java.io.DataInputStream
import java.io.DataOutputStream
import java.security.MessageDigest

internal data class CachedTile(
    val caption: String, val kind: Int, val links: List<String>, val fullKey: String, val png: ByteArray
)
internal data class CachedFeed(
    val items: List<Item>, val tiles: Map<String, CachedTile>, val anchor: String?, val offset: Int
)

// All mutations run on storeWorker. Preview workers only read atomically replaced files.
// The index is encrypted separately so startup never has to read full-size images.
internal class FeedCache(private val disk: Vault, val group: RelayPair) {
    private val scope = hash(group.base + "\n" + group.digest + "\n" +
        java.util.Base64.getEncoder().encodeToString(group.key.encoded))
    private val index = "$scope.index"
    private var entries = emptyList<Item>()
    private var anchor: String? = null
    private var offset = 0
    private val tiles = mutableMapOf<String, CachedTile>()

    private fun hash(value: String) = java.util.Base64.getUrlEncoder().withoutPadding()
        .encodeToString(MessageDigest.getInstance("SHA-256").digest(value.toByteArray()))

    private fun name(item: Item) = hash("$scope/${item.id}/${item.createdAt}/${item.size}") + ".data"

    fun restore(now: Long): CachedFeed? {
        val saved = try {
            DataInputStream(disk.load(index, Wire.MAX).inputStream()).use { input ->
                with(input) {
                    require(readInt() == 1)
                    val id = readUTF().ifEmpty { null }
                    val y = readInt()
                    val decoded = mutableMapOf<String, CachedTile>()
                    val items = List(readInt().also { require(it in 0..Wire.COUNT) }) {
                        val item = Item(readUTF(), readLong(), readInt(), 0)
                        if (readBoolean()) {
                            val caption = readUTF()
                            val kind = readInt()
                            require(kind == Wire.TEXT || kind == Wire.PNG)
                            val key = readUTF()
                            val links = List(readInt().also { require(it in 0..8) }) { readUTF() }
                            val png = ByteArray(readInt().also { require(it in 0..65536) })
                            readFully(png)
                            decoded[item.id] = CachedTile(caption, kind, links, key, png)
                        }
                        item
                    }
                    require(read() == -1)
                    CachedFeed(items, decoded, id, y)
                }
            }
        } catch (_: Exception) {
            disk.pruneCache(emptySet())
            return null
        }
        entries = sharedFeed(saved.items, now)
        anchor = saved.anchor?.takeIf { id -> entries.any { it.id == id } }
        offset = saved.offset
        tiles.putAll(saved.tiles.filterKeys { id -> entries.any { it.id == id } })
        prune()
        if (entries.size != saved.items.size) save()
        return CachedFeed(entries, tiles.toMap(), anchor, offset)
    }

    fun sync(next: List<Item>) {
        if (sameFeed(entries, next)) return
        val old = entries.associateBy { it.id }
        entries = next
        tiles.keys.retainAll(next.filter { item -> old[item.id]?.let { sameEntry(it, item) } == true }.map { it.id }.toSet())
        if (next.none { it.id == anchor }) anchor = null
        prune()
        save()
    }

    fun position(id: String?, y: Int) {
        if (anchor == id && offset == y) return
        anchor = id
        offset = y
        save()
    }

    fun read(item: Item, now: Long): Payload? {
        if (item.createdAt <= now - Wire.TTL) return null
        return try {
            Payload.parse(disk.load(name(item), item.size)).also {
                require(it.bytes.size + Wire.OVERHEAD == item.size)
            }
        } catch (_: Exception) { null }
    }

    fun put(item: Item, data: Payload?, tile: CachedTile?) {
        if (entries.none { sameEntry(it, item) }) return
        if (data != null) {
            require(data.bytes.size + Wire.OVERHEAD == item.size)
            disk.write(name(item), data.encode())
        }
        if (tile != null) {
            tiles[item.id] = tile
            save()
        }
    }

    private fun prune() = disk.pruneCache(entries.mapTo(mutableSetOf(index)) { name(it) })

    private fun save() {
        val bytes = ByteArrayOutputStream()
        DataOutputStream(bytes).use { out ->
            with(out) {
                writeInt(1)
                writeUTF(anchor.orEmpty())
                writeInt(offset)
                writeInt(entries.size)
                for (item in entries) {
                    writeUTF(item.id)
                    writeLong(item.createdAt)
                    writeInt(item.size)
                    val tile = tiles[item.id]
                    writeBoolean(tile != null)
                    if (tile == null) continue
                    writeUTF(tile.caption)
                    writeInt(tile.kind)
                    writeUTF(tile.fullKey)
                    writeInt(tile.links.size)
                    tile.links.forEach { writeUTF(it) }
                    writeInt(tile.png.size)
                    write(tile.png)
                }
            }
        }
        require(bytes.size() <= Wire.MAX - 28)
        disk.write(index, bytes.toByteArray())
    }
}
