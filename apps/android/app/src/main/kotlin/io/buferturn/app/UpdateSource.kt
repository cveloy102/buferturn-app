package io.buferturn.app

import java.io.ByteArrayOutputStream
import java.io.InputStream
import java.net.CookieHandler
import java.net.URI
import javax.net.ssl.HttpsURLConnection

internal interface UpdateSource {
    fun offer(local: UpdateWire.Installed, pin: String): UpdateWire.Offer?
    fun readAsset(id: Long, expected: Long, use: (InputStream) -> Unit)
}

/** Anonymous requests to a fixed public GitHub repository; no auth or cookies. */
internal class GitHubUpdates(private val digestMode: Boolean = false) : UpdateSource {
    private val repo = UpdateWire.REPO
    private val base = "https://api.github.com/repos/" + repo

    override fun offer(local: UpdateWire.Installed, pin: String): UpdateWire.Offer? {
        if (!digestMode && UpdateWire.parsePin(pin) == null) throw UpdateRejected("Ключ проверки обновлений непригоден.")
        val raw = get(URI("$base/releases?per_page=30"), "application/vnd.github+json", false, 2_097_152)
        val releases = StrictUpdateJson.parse(raw)
        if (digestMode) return UpdateIndex.digestOffer(releases, local)
        val candidate = UpdateIndex.candidate(releases, local) ?: return null
        val details = candidate.manifest
        val apk = candidate.apk
        val bytes = get(assetUri(details.id), "application/octet-stream", true, UpdateWire.MAX_MANIFEST, details.size)
        if (bytes.size.toLong() != details.size || details.digest?.let { it != UpdateWire.sha256(bytes) } == true)
            throw UpdateRejected("Файл манифеста не совпадает с метаданными GitHub.")
        val verified = UpdateWire.verify(bytes, pin, local, "v" + candidate.version.text)
        if (apk.size != verified.size || apk.digest?.let { it != verified.sha256 } == true)
            throw UpdateRejected("APK не совпадает с подписанными метаданными выпуска.")
        return UpdateWire.Offer(verified, apk.id)
    }

    private fun assetUri(id: Long): URI {
        if (id <= 0) throw UpdateRejected("Некорректный файл выпуска.")
        return URI("$base/releases/assets/$id")
    }

    override fun readAsset(id: Long, expected: Long, use: (InputStream) -> Unit) {
        request(assetUri(id), "application/octet-stream", true, expected, use)
    }

    private fun get(uri: URI, accept: String, redirect: Boolean, size: Int, expected: Long? = null): ByteArray {
        var value = byteArrayOf()
        request(uri, accept, redirect, expected) { input ->
            val out = ByteArrayOutputStream()
            val buffer = ByteArray(8192)
            while (true) {
                val read = input.read(buffer)
                if (read < 0) break
                if (out.size() + read > size) throw UpdateRejected("Сведения об обновлении слишком велики.")
                out.write(buffer, 0, read)
            }
            value = out.toByteArray()
        }
        return value
    }

    private fun request(uri: URI, accept: String, redirect: Boolean, expected: Long?, use: (InputStream) -> Unit) {
        if (uri.scheme != "https" || uri.host != "api.github.com" || uri.userInfo != null ||
            uri.port != -1 || uri.fragment != null || !uri.path.startsWith("/repos/" + repo + "/")) {
            throw UpdateRejected("Неподходящий адрес выпуска.")
        }
        if (CookieHandler.getDefault() != null) throw UpdateRejected("Невозможно безопасно проверить источник обновлений.")
        try {
            getOnce(uri, accept, redirect, expected, use)?.let { target ->
                getOnce(target, "application/octet-stream", false, expected, use)
            }
        } catch (error: UpdateRejected) { throw error }
        catch (_: Exception) { throw UpdateRejected("Нет связи с источником обновлений. Повтори позже.") }
    }

    private fun getOnce(uri: URI, accept: String, mayRedirect: Boolean, expected: Long?, use: (InputStream) -> Unit): URI? {
        val client = uri.toURL().openConnection() as HttpsURLConnection
        try {
            client.requestMethod = "GET"
            client.instanceFollowRedirects = false
            client.useCaches = false
            client.connectTimeout = 10_000
            client.readTimeout = 20_000
            client.setRequestProperty("Accept", accept)
            client.setRequestProperty("Accept-Encoding", "identity")
            client.setRequestProperty("User-Agent", "BuferTURN-Android-Updater")
            client.setRequestProperty("X-GitHub-Api-Version", "2026-03-10")
            val status = client.responseCode
            if (mayRedirect && status == 302) {
                val locations = client.headerFields.entries
                    .filter { (key, _) -> key.equals("Location", ignoreCase = true) }
                    .flatMap { it.value }
                return UpdateIndex.redirect(locations)
            }
            if (status != 200) {
                throw UpdateRejected(if (status in setOf(401, 403, 404)) "Публичный выпуск недоступен или GitHub ограничил частоту запросов."
                    else "Источник обновлений недоступен. Повтори позже.")
            }
            val lengths = client.headerFields.entries
                .filter { (key, _) -> key.equals("Content-Length", ignoreCase = true) }
                .flatMap { it.value }
            if (lengths.isNotEmpty()) {
                val length = lengths.singleOrNull()?.takeIf { Regex("[0-9]{1,19}").matches(it) }?.toLongOrNull()
                if (length == null || expected != null && length != expected)
                    throw UpdateRejected("HTTP-размер файла не совпадает с метаданными выпуска.")
            }
            client.inputStream.use(use)
            return null
        } finally { client.disconnect() }
    }
}
