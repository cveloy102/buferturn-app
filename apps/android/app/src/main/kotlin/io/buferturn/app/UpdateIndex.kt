package io.buferturn.app

/** Selection independent of transport. Values must come from the strict JSON reader. */
internal object UpdateIndex {
    data class Num(val text: String)
    data class Asset(val id: Long, val size: Long, val digest: String?)
    data class Candidate(val version: UpdateWire.Version, val manifest: Asset, val apk: Asset)
    fun candidate(releases: List<*>, local: UpdateWire.Installed): Candidate? {
        if (releases.size > 30) reject()
        val eligible = releases.mapNotNull { raw ->
            val release = raw as? Map<*, *> ?: reject()
            val tag = release["tag_name"] as? String ?: reject()
            val draft = release["draft"] as? Boolean ?: reject()
            val pre = release["prerelease"] as? Boolean ?: reject()
            val version = tag.takeIf { it.startsWith('v') }?.substring(1)?.let(UpdateWire::version)
            if (version == null || draft || !local.accepts(version)) null else Triple(version, pre, release["assets"])
        }.sortedByDescending { it.first }
        if (eligible.map { it.first.text }.distinct().size != eligible.size) reject()
        for ((version, prerelease, raw) in eligible) {
            val assets = raw as? List<*> ?: reject()
            if (assets.size > 256) reject()
            val byName = LinkedHashMap<String, Map<*, *>>()
            for (record in assets) {
                val entry = record as? Map<*, *> ?: reject()
                val name = entry["name"] as? String ?: reject()
                if (byName.put(name, entry) != null) reject()
            }
            val manifest = byName[UpdateWire.MANIFEST_NAME]
            val apk = byName["BuferTURN-" + version.text + "-android.apk"]
            if (manifest == null && apk == null) continue // only another platform is published here
            if (manifest == null || apk == null || prerelease != version.pre.isNotEmpty()) reject()
            val manifestAsset = validate(manifest)
            val apkAsset = validate(apk)
            if (manifestAsset.id == apkAsset.id || manifestAsset.size > UpdateWire.MAX_MANIFEST ||
                apkAsset.size > UpdateWire.MAX_APK) reject()
            return Candidate(version, manifestAsset, apkAsset)
        }
        return null
    }

    /** Public digest mode starts with the latest compatible version, not the first available APK. */
    fun digestOffer(releases: List<*>, local: UpdateWire.Installed): UpdateWire.Offer? {
        if (releases.size > 30) reject()
        data class Release(val version: UpdateWire.Version, val pre: Boolean, val assets: Any?, val id: Long)
        val matches = releases.mapNotNull { raw ->
            val release = raw as? Map<*, *> ?: reject()
            val tag = release["tag_name"] as? String ?: reject()
            val draft = release["draft"] as? Boolean ?: reject()
            val pre = release["prerelease"] as? Boolean ?: reject()
            val version = tag.takeIf { it.startsWith('v') }?.substring(1)?.let(UpdateWire::version)
            if (version == null || draft || !local.accepts(version)) null else Release(version, pre, release["assets"], positive(release, "id"))
        }
        if (matches.map { it.version.text }.distinct().size != matches.size ||
            matches.map { it.id }.distinct().size != matches.size) reject()
        val latest = matches.maxByOrNull { it.version } ?: return null
        if (latest.pre != latest.version.pre.isNotEmpty()) reject()
        val records = latest.assets as? List<*> ?: reject()
        if (records.size > 256) reject()
        val name = "BuferTURN-" + latest.version.text + "-android.apk"
        var chosen: Map<*, *>? = null
        val names = HashSet<String>()
        val ids = HashSet<Long>()
        for (raw in records) {
            val entry = raw as? Map<*, *> ?: reject()
            val entryName = entry["name"] as? String ?: reject()
            if (!names.add(entryName) || !ids.add(positive(entry, "id"))) reject()
            if (entryName == name) chosen = entry
        }
        val apk = validate(chosen ?: reject())
        val sha = apk.digest ?: reject()
        if (apk.size > UpdateWire.MAX_APK) reject()
        // GitHub has no Android versionCode. Android's archive reader verifies it against the
        // installed package at download and at the installer handoff; never infer it from SemVer.
        return UpdateWire.Offer(UpdateWire.Manifest(latest.version, null, name, apk.size, sha), apk.id, latest.id)
    }

    private fun positive(asset: Map<*, *>, field: String): Long {
        val code = (asset[field] as? Num)?.text ?: reject()
        if (!Regex("[1-9][0-9]{0,18}").matches(code)) reject()
        return (code.toLongOrNull() ?: reject()).takeIf { it > 0 } ?: reject()
    }

    private fun validate(asset: Map<*, *>): Asset {
        if (asset["state"] != "uploaded") reject()
        val hash = asset["digest"]?.let { it as? String ?: reject() }
        if (hash != null && !Regex("sha256:[0-9a-f]{64}").matches(hash)) reject()
        return Asset(positive(asset, "id"), positive(asset, "size"), hash?.removePrefix("sha256:"))
    }

    fun redirect(location: List<String>): java.net.URI {
        val value = location.singleOrNull()?.takeIf { it.length in 1..8192 && '\\' !in it } ?: reject()
        val next = try { java.net.URI(value) } catch (_: Exception) { reject() }
        if (next.scheme != "https" || next.host != "release-assets.githubusercontent.com" ||
            next.port != -1 && next.port != 443 || next.rawUserInfo != null || next.rawFragment != null ||
            next.rawPath.isNullOrEmpty() || !next.rawPath.startsWith("/") || next.rawPath.startsWith("//") ||
            Regex("(?i)%5c").containsMatchIn(next.rawPath)) reject()
        return next
    }

    private fun reject(): Nothing = throw UpdateRejected("Некорректный или неполный выпуск Android на GitHub.")
}
