package io.buferturn.app

import java.net.URI

internal object WebLinks {
    private const val MAX = 2048
    private val tokens = Regex("(?<![A-Za-z0-9._%+:/\\\\-])https?://[^ <>\"'\u0060\r\n]+", RegexOption.IGNORE_CASE)
    private val escapes = Regex("%([0-9A-Fa-f]{2})")
    private val label = Regex("[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?")
    private val port = Regex("[0-9]{1,5}")
    private val hexPart = Regex("0[xX][a-fA-F0-9]*")

    fun extract(text: String): List<String> {
        if (text.indices.any { index ->
            val c = text[index]
            (c in '\u0000'..'\u001f' && c != '\n' && !(c == '\r' && text.getOrNull(index + 1) == '\n')) ||
                c in '\u007f'..'\u009f'
        }) return emptyList()
        val links = linkedSetOf<String>()
        for (match in tokens.findAll(text)) {
            // Avoid copying a large token just to reject it. A small punctuation tail can still be trimmed.
            if (match.range.last - match.range.first >= MAX + 64) continue
            validate(trimTail(match.value))?.let(links::add)
            if (links.size == 8) break
        }
        return links.toList()
    }

    private fun trimTail(source: String): String {
        val remaining = intArrayOf(0, 0, 0)
        for (c in source) when (c) {
            '(' -> remaining[0]++
            ')' -> remaining[0]--
            '[' -> remaining[1]++
            ']' -> remaining[1]--
            '{' -> remaining[2]++
            '}' -> remaining[2]--
        }
        var end = source.length
        while (end > 0) {
            when (source[end - 1]) {
                '.', ',', ';', '!' -> Unit
                ')' -> if (remaining[0]++ >= 0) break
                ']' -> if (remaining[1]++ >= 0) break
                '}' -> if (remaining[2]++ >= 0) break
                else -> break
            }
            end--
        }
        return source.substring(0, end)
    }

    fun validate(value: String): String? {
        if (value.length !in 1..MAX || value.any { it !in '!'..'~' || it == '\\' }) return null
        val cut = value.indexOf("://")
        if (cut !in 4..5) return null
        val scheme = value.substring(0, cut).lowercase(java.util.Locale.ROOT)
        if (scheme != "http" && scheme != "https") return null
        val normalized = scheme + value.substring(cut)
        val uri = try { URI(normalized) } catch (_: Exception) { return null }
        if (uri.isOpaque || uri.rawUserInfo != null) return null
        val host = uri.host ?: return null
        val authority = uri.rawAuthority ?: return null
        if (!authority.startsWith(host) || '%' in host || '@' in authority) return null
        val remainder = authority.substring(host.length)
        if (remainder.isNotEmpty()) {
            if (!remainder.startsWith(':')) return null
            val digits = remainder.substring(1)
            if (!port.matches(digits) || digits.toInt() !in 1..65535) return null
        }
        if (!host.startsWith('[')) {
            val name = host.removeSuffix(".")
            val labels = name.split(".")
            if (name.length !in 1..253 || labels.any { !label.matches(it) }) return null
            // Do not let a browser reinterpret shorthand, hexadecimal or octal hosts as IPv4.
            if (labels.all { it.all(Char::isDigit) || hexPart.matches(it) } &&
                (labels.size != 4 || labels.any {
                    (it.length > 1 && it.startsWith('0')) || (it.toIntOrNull() ?: -1) !in 0..255
                })) return null
        }
        if (escapes.findAll(normalized).any {
            val code = it.groupValues[1].toInt(16)
            code <= 31 || code == 127 || code == 92
        }) return null
        return normalized
    }

    fun route(links: List<String>, open: (String) -> Unit, choose: (List<String>) -> Unit) {
        when (links.size) {
            0 -> Unit
            1 -> open(links[0])
            else -> choose(links)
        }
    }

    fun activate(value: String, open: (String) -> Unit): Boolean {
        val safe = validate(value) ?: return false
        return try { open(safe); true } catch (_: RuntimeException) { false }
    }
}
