package io.buferturn.app

import android.util.JsonReader
import android.util.JsonToken
import java.io.ByteArrayInputStream
import java.io.InputStreamReader

internal object StrictUpdateJson {
    fun parse(bytes: ByteArray): List<*> =
        JsonReader(InputStreamReader(ByteArrayInputStream(bytes), Charsets.UTF_8.newDecoder())).use { r ->
            r.isLenient = false
            val result = value(r, 0) as? List<*> ?: reject()
            if (r.peek() != JsonToken.END_DOCUMENT) reject()
            result
        }

    private fun value(r: JsonReader, depth: Int): Any? {
        if (depth > 32) reject()
        return when (r.peek()) {
            JsonToken.BEGIN_OBJECT -> {
                r.beginObject()
                val result = LinkedHashMap<String, Any?>()
                while (r.hasNext()) {
                    val key = r.nextName()
                    if (result.containsKey(key) || result.size >= 512) reject()
                    result[key] = value(r, depth + 1)
                }
                r.endObject()
                result
            }
            JsonToken.BEGIN_ARRAY -> {
                r.beginArray()
                val result = ArrayList<Any?>()
                while (r.hasNext()) {
                    if (result.size >= 256) reject()
                    result.add(value(r, depth + 1))
                }
                r.endArray()
                result
            }
            JsonToken.STRING -> r.nextString()
            JsonToken.NUMBER -> UpdateIndex.Num(r.nextString())
            JsonToken.BOOLEAN -> r.nextBoolean()
            JsonToken.NULL -> { r.nextNull(); null }
            else -> reject()
        }
    }

    private fun reject(): Nothing = throw UpdateRejected("Список выпусков GitHub повреждён.")
}
