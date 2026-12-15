package io.buferturn.app

import java.io.File
import java.io.InputStream
import java.math.BigInteger
import java.security.KeyFactory
import java.security.MessageDigest
import java.security.Signature
import java.security.interfaces.RSAPublicKey
import java.security.spec.X509EncodedKeySpec
import java.util.Base64

internal open class UpdateRejected(message: String) : java.io.IOException(message)

internal class UpdateChanged : UpdateRejected("Выпуск изменился. Проверь обновления ещё раз.")

internal object UpdateWire {
    const val MANIFEST_NAME = "BuferTURN-update-v1-android-universal.txt"
    const val REPO = "cveloy102/buferturn-app"
    const val DIGEST_MODE = "github-digest"
    const val SIGNED_MODE = "github-public"
    fun enables(mode: String, repository: String, pin: String, channel: String, build: String, local: Installed?): Boolean {
        if (local == null || channel != local.channel || build != local.build.toString()) return false
        return when (mode) {
            DIGEST_MODE -> repository == REPO && pin.isEmpty()
            SIGNED_MODE -> repository == REPO && parsePin(pin) != null
            else -> false
        }
    }
    const val MAX_MANIFEST = 4096
    const val MAX_APK = 512L * 1024 * 1024
    private val stable = Regex("[0-9]+\\.[0-9]+\\.[0-9]+")
    private val rc = Regex("[0-9]+\\.[0-9]+\\.[0-9]+-rc\\.[1-9][0-9]{0,9}")
    private val qa = Regex("[0-9]+\\.[0-9]+\\.[0-9]+-(?:rc\\.[1-9][0-9]{0,9}-feed\\.|feed\\.)?qa\\.[1-9][0-9]{0,9}")
    private val versionFormat = Regex("(?:0|[1-9][0-9]{0,9})(?:\\.(?:0|[1-9][0-9]{0,9})){2}(?:-[0-9a-z-]+(?:\\.[0-9a-z-]+)*)?")
    private val countFormat = Regex("[1-9][0-9]{0,9}")

    data class Version(val text: String, val core: List<Int>, val pre: List<String>) : Comparable<Version> {
        override fun compareTo(other: Version): Int {
            for (i in core.indices) core[i].compareTo(other.core[i]).takeIf { it != 0 }?.let { return it }
            if (pre.isEmpty() || other.pre.isEmpty()) return when {
                pre.isEmpty() && other.pre.isNotEmpty() -> 1
                pre.isNotEmpty() && other.pre.isEmpty() -> -1
                else -> 0
            }
            for (i in 0 until minOf(pre.size, other.pre.size)) {
                val a = pre[i]
                val b = other.pre[i]
                val an = a.all(Char::isDigit)
                val bn = b.all(Char::isDigit)
                val n = when {
                    an && bn -> if (a.length != b.length) a.length.compareTo(b.length) else a.compareTo(b)
                    an -> -1
                    bn -> 1
                    else -> a.compareTo(b)
                }
                if (n != 0) return n
            }
            return pre.size.compareTo(other.pre.size)
        }
    }

    data class Installed(val version: Version, val build: Long, val channel: String) {
        fun accepts(next: Version): Boolean = next > version && when (channel) {
            "stable" -> stable.matches(next.text)
            "rc" -> stable.matches(next.text) || rc.matches(next.text)
            "qa" -> qaFamily(version.text) == qaFamily(next.text) && qaFamily(next.text) != null
            else -> false
        }
    }
    data class Manifest(val version: Version, val build: Long?, val asset: String, val size: Long, val sha256: String)
    data class Offer(val manifest: Manifest, val assetId: Long, val releaseId: Long? = null)

    fun version(value: String): Version? {
        if (value.length !in 1..80 || !versionFormat.matches(value)) return null
        if (!stable.matches(value) && !rc.matches(value) && !qa.matches(value)) return null
        val numbered = value.substringAfter('-', "").replace("-feed.", ".").split('.')
        if (numbered.any { it.all(Char::isDigit) && it.isNotEmpty() && it.toIntOrNull() == null }) return null
        val parts = value.split('-', limit = 2)
        val pre = parts.getOrNull(1)?.split('.') ?: emptyList()
        if (pre.any { it.all(Char::isDigit) && it.length > 1 && it[0] == '0' }) return null
        val core = parts[0].split('.').map { it.toIntOrNull() ?: return null }
        return Version(value, core, pre)
    }

    private fun qaFamily(value: String): String? = if (!qa.matches(value)) null else when {
        value.contains("-rc.") -> "rc-feed:" + value.substringAfter("-rc.").substringBefore("-feed.")
        value.contains("-feed.") -> "feed"
        else -> "qa"
    }

    fun installed(name: String, build: Long): Installed? {
        val v = version(name) ?: return null
        if (build <= 0) return null
        val channel = when {
            stable.matches(name) -> "stable"
            rc.matches(name) -> "rc"
            qaFamily(name) != null -> "qa"
            else -> return null
        }
        return Installed(v, build, channel)
    }

    fun verify(bytes: ByteArray, publicKey: String, local: Installed, releaseTag: String): Manifest {
        if (bytes.isEmpty() || bytes.size > MAX_MANIFEST || bytes.any { it != 10.toByte() && it.toInt() !in 32..126 }) reject()
        val lines = bytes.toString(Charsets.US_ASCII).split('\n')
        if (lines.size != 12 || lines.last() != "" || lines[0] != "buferturn-update-v1") reject()
        fun v(i: Int, key: String): String {
            val prefix = "$key="
            val line = lines[i]
            if (!line.startsWith(prefix) || line.length == prefix.length) reject()
            return line.substring(prefix.length)
        }
        val proof = v(10, "signature")
        val ok = try {
            val key = parsePin(publicKey) ?: reject()
            val sig = canonical64(proof)
            key.modulus.bitLength() == 3072 && key.publicExponent == BigInteger.valueOf(65537) && sig.size == 384 &&
                Signature.getInstance("SHA256withRSA").run {
                    initVerify(key)
                    update(lines.take(10).joinToString("\n", postfix = "\n").toByteArray(Charsets.US_ASCII))
                    verify(sig)
                }
        } catch (_: Exception) { false }
        if (!ok) throw UpdateRejected("Подпись сведений об обновлении не прошла проверку.")
        if (v(1, "repo") != REPO || v(4, "platform") != "android" || v(5, "arch") != "universal") reject()
        val next = version(v(3, "version")) ?: reject()
        val buildString = v(6, "build")
        val sizeString = v(8, "size")
        if (!countFormat.matches(buildString) || !countFormat.matches(sizeString)) reject()
        val build = buildString.toLong()
        val size = sizeString.toLong()
        val channel = installed(next.text, build)?.channel ?: reject()
        if (v(2, "channel") != channel || releaseTag != "v" + next.text ||
            !local.accepts(next) || build <= local.build || build > 2_147_483_647L || size !in 1..MAX_APK) reject()
        val asset = v(7, "asset")
        val digest = v(9, "sha256")
        if (asset != "BuferTURN-" + next.text + "-android.apk" || !Regex("[0-9a-f]{64}").matches(digest)) reject()
        return Manifest(next, build, asset, size, digest)
    }

    fun parsePin(value: String): RSAPublicKey? = try {
        if (value.length !in 1..1024) reject()
        val der = canonical64(value)
        val key = KeyFactory.getInstance("RSA").generatePublic(X509EncodedKeySpec(der)) as RSAPublicKey
        key.takeIf { it.modulus.bitLength() == 3072 && it.publicExponent == BigInteger.valueOf(65537) &&
            it.encoded.contentEquals(der) }
    } catch (_: Exception) { null }

    fun verifyFile(file: File, expected: Manifest) {
        if (!file.isFile || file.length() != expected.size)
            throw UpdateRejected("Размер APK изменился. Скачай его заново.")
        val digest = MessageDigest.getInstance("SHA-256")
        var size = 0L
        file.inputStream().use { input ->
            val buffer = ByteArray(32 * 1024)
            while (true) {
                val count = input.read(buffer)
                if (count < 0) break
                size += count
                if (size > expected.size) throw UpdateRejected("Размер APK изменился. Скачай его заново.")
                digest.update(buffer, 0, count)
            }
        }
        val hex = digest.digest().joinToString("") { byte -> "%02x".format(java.util.Locale.ROOT, byte.toInt() and 255) }
        if (size != expected.size || hex != expected.sha256)
            throw UpdateRejected("SHA-256 APK изменился. Скачай его заново.")
    }

    private fun canonical64(value: String): ByteArray {
        val decoded = Base64.getDecoder().decode(value)
        if (Base64.getEncoder().encodeToString(decoded) != value) reject()
        return decoded
    }

    fun writeVerified(input: InputStream, destination: File, expected: Manifest, progress: (Int) -> Unit) {
        try {
            val digest = MessageDigest.getInstance("SHA-256")
            var bytes = 0L
            var previous = -1
            destination.outputStream().use { out ->
                val buffer = ByteArray(32 * 1024)
                while (true) {
                    val read = input.read(buffer)
                    if (read < 0) break
                    bytes += read
                    if (bytes > expected.size) throw UpdateRejected("Размер APK не совпадает с подписанными сведениями.")
                    digest.update(buffer, 0, read)
                    out.write(buffer, 0, read)
                    val p = (bytes * 100 / expected.size).toInt()
                    if (p != previous) { previous = p; progress(p) }
                }
            }
            val actual = digest.digest().joinToString("") { byte -> "%02x".format(java.util.Locale.ROOT, byte.toInt() and 255) }
            if (bytes != expected.size || actual != expected.sha256) {
                throw UpdateRejected("Контрольная сумма APK не совпадает. Файл не установлен.")
            }
        } catch (problem: Exception) {
            destination.delete()
            throw problem
        }
    }

    fun sha256(value: ByteArray): String = MessageDigest.getInstance("SHA-256").digest(value)
        .joinToString("") { byte -> "%02x".format(java.util.Locale.ROOT, byte.toInt() and 255) }

    private fun reject(): Nothing = throw UpdateRejected("Сведения об обновлении повреждены или не подходят этому приложению.")
}
