package io.buferturn.app

import java.nio.file.Files
import javax.crypto.KeyGenerator

object FeedCacheChecks {
    @JvmStatic fun main(args: Array<String>) {
        val dir = Files.createTempDirectory("feed-cache").toFile()
        try {
            val root = Vault(dir, KeyGenerator.getInstance("AES").generateKey())
            val disk = root.feedCache()
            val device = "dt2." + "A".repeat(43) + "." + "B".repeat(42) + "A"
            val group = Wire.Pair("https://example.invalid", device)
            val now = 1_800_000_000_000L
            val data = Wire.Payload.text("private clipboard test")
            val id = "10101010-0000-4000-8000-000000000000"
            val item = Wire.Item(id, now, data.bytes.size + Wire.OVERHEAD, 0)
            val tile = CachedTile("private clipboard test", Wire.TEXT, listOf("https://example.org"),
                payloadKey(data.kind, data.bytes), byteArrayOf())
            fun cache() = FeedCache(disk, group)
            fun populate() = cache().apply {
                sync(listOf(item))
                put(item, data, tile)
                position(id, -12)
            }
            val files = dir.resolve("shared-feed")
            check(cache().restore(now) == null)
            populate()
            for (file in files.listFiles()!!) {
                check(!file.name.contains(id))
                check(!file.readBytes().toString(Charsets.ISO_8859_1).contains(tile.caption))
            }
            val cold = cache()
            val saved = cold.restore(now)!!
            check(saved.anchor == id && saved.offset == -12)
            check(sameFeed(saved.items, listOf(item)))
            check(saved.tiles[id]!!.links == tile.links && saved.tiles[id]!!.fullKey == tile.fullKey)
            check(cold.read(item, now)!!.bytes.contentEquals(data.bytes))
            check(cold.read(item, now + Wire.TTL) == null)
            val changed = Wire.Item(id, now + 1, item.size, 0)
            cold.sync(listOf(changed))
            cold.put(item, data, tile)
            check(cold.read(item, now) == null && cache().restore(now)!!.tiles.isEmpty())
            populate().sync(emptyList())
            check(cache().restore(now)!!.items.isEmpty() && cache().read(item, now) == null)
            populate()
            check(cache().restore(now + Wire.TTL)!!.items.isEmpty())
            check(cache().read(item, now) == null)
            populate()
            val other = Wire.Pair("https://other.invalid", device)
            check(FeedCache(disk, other).restore(now) == null && files.list()!!.isEmpty())
            populate()
            files.listFiles()!!.single { it.extension == "data" }.writeBytes(ByteArray(40))
            check(cache().read(item, now) == null)
            files.listFiles()!!.single { it.extension == "index" }.writeBytes(ByteArray(40))
            check(cache().restore(now) == null && files.list()!!.isEmpty())
            populate()
            disk.pruneCache(emptySet())
            check(cache().restore(now) == null)
            println("Feed cache checks passed")
        } finally {
            dir.deleteRecursively()
        }
    }
}
