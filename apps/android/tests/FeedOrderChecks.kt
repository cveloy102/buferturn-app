package io.buferturn.app

import io.buferturn.app.Wire.Item
import io.buferturn.app.Wire.PNG
import io.buferturn.app.Wire.TEXT
import io.buferturn.app.Wire.TTL

object FeedOrderChecks {
    @JvmStatic fun main(args: Array<String>) {
        val now = 1_800_000_000_000L
        fun row(n: Int, ms: Long = now) =
            Item("%08x-0000-4000-8000-000000000000".format(java.util.Locale.ROOT, n), ms, 128, 0)
        val newer = row(9)
        val tied = row(1)
        val older = row(2, now - 1)
        val expired = row(3, now - TTL)
        val ordered = sharedFeed(listOf(older, newer, tied, expired), now)
        check(ordered == listOf(newer, tied, older)) // reverse UUID order must survive equal timestamps
        check(sharedFeed((1..55).map { row(it) }, now).size == 50)
        val large = (1..6).map { Item(row(it).id, now, Wire.MAX + Wire.OVERHEAD, 0) }
        check(sharedFeed(large, now) == large.take(4)) // five encrypted 5 MiB payloads exceed the byte quota
        check(!sameEntry(newer, row(9, now - 1)))
        val bytes = "a".repeat(150).toByteArray()
        val key = payloadKey(TEXT, bytes)
        val otherTail = payloadKey(TEXT, bytes.copyOf().also { it[it.lastIndex] = 98 })
        val image = payloadKey(PNG, bytes)
        check(key != image && key != otherTail)
        check(visibleFeed(ordered) { null } == ordered) // undecoded rows stay visible
        val keys = mutableMapOf(older.id to key)
        check(visibleFeed(ordered) { keys[it.id] } == ordered)
        keys[newer.id] = key
        keys[tied.id] = otherTail
        check(visibleFeed(ordered) { keys[it.id] } == listOf(newer, tied))
        keys[tied.id] = key
        check(visibleFeed(ordered) { keys[it.id] } == listOf(newer))
        check(visibleFeed(ordered.drop(1)) { keys[it.id] } == listOf(tied)) // next visible on removal
        check(visibleFeed(ordered) { image } == listOf(newer))
        check(ordered.size == 3)
        println("Stable relay order, TTL/count and full-payload display projection passed")
    }
}
