package io.buferturn.app

import java.io.File

object DigestUpdateChecks {
    @JvmStatic fun main(args: Array<String>) {
        val repo = "cveloy102/buferturn-app"
        val oldRepo = "cveloy102/buferturn"
        val mode = "github-digest"
        val local = checkNotNull(UpdateWire.installed("1.0.0-rc.1", 9901))
        val payload = "fixture APK bytes".toByteArray()
        val sha = UpdateWire.sha256(payload)
        fun asset(version: String, id: String = "111", size: String = payload.size.toString(),
                  hash: Any? = "sha256:$sha", state: String = "uploaded", name: String? = null) =
            mapOf("name" to (name ?: "BuferTURN-$version-android.apk"), "id" to UpdateIndex.Num(id),
                  "size" to UpdateIndex.Num(size), "state" to state, "digest" to hash,
                  "url" to "https://invalid.example/never-used")
        fun release(version: String, assets: List<Map<String, Any?>> = listOf(asset(version)),
                    draft: Any = false, pre: Any = version.contains("-"),
                    id: String = ((version.hashCode().toLong() and 0x7fffffffL) + 1L).toString()) =
            mapOf("tag_name" to "v$version", "draft" to draft, "prerelease" to pre, "assets" to assets, "id" to UpdateIndex.Num(id))
        val old = release("1.0.0-rc.2")
        val newest = "1.0.0-rc.3"
        val accepted = checkNotNull(UpdateIndex.digestOffer(listOf(old, release(newest)), local))
        check(accepted.assetId == 111L && accepted.manifest.version.text == newest &&
            accepted.manifest.build == null && accepted.manifest.sha256 == sha && accepted.manifest.size == payload.size.toLong())
        fun reject(f: () -> Unit) {
            try { f(); error("Malformed candidate was not rejected") } catch (_: UpdateRejected) {}
        }
        fun rejectsLatest(candidate: Map<String, Any?>) =
            reject { UpdateIndex.digestOffer(listOf(old, candidate), local) }

        check(UpdateWire.enables(mode, repo, "", "rc", "9901", local))
        check(!UpdateWire.enables("off", repo, "", "rc", "9901", local))
        check(!UpdateWire.enables(mode, oldRepo, "", "rc", "9901", local))
        check(!UpdateWire.enables(mode, repo, "unused", "rc", "9901", local))
        check(!UpdateWire.enables(mode, repo, "", "stable", "9901", local))
        check(!UpdateWire.enables(mode, repo, "", "rc", "9900", local))
        check(!UpdateWire.enables("github-public", repo, "", "rc", "9901", local))

        check(UpdateIndex.digestOffer(listOf(release("1.0.0-rc.1"), release("0.9.9")), local) == null)
        rejectsLatest(release(newest, emptyList()))
        rejectsLatest(release(newest, id = "0"))
        val recreated = checkNotNull(UpdateIndex.digestOffer(listOf(release(newest, id = "12345")), local))
        check(recreated.assetId == accepted.assetId && recreated.manifest == accepted.manifest &&
            recreated != accepted && recreated.releaseId == 12345L)
        rejectsLatest(release(newest, listOf(asset(newest, name = "different.apk"))))
        rejectsLatest(release(newest, listOf(asset(newest, hash = null))))
        rejectsLatest(release(newest, listOf(asset(newest, hash = "sha256:" + "A".repeat(64)))))
        rejectsLatest(release(newest, listOf(asset(newest, hash = "sha512:$sha"))))
        rejectsLatest(release(newest, listOf(asset(newest, state = "new"))))
        rejectsLatest(release(newest, listOf(asset(newest, id = "0"))))
        rejectsLatest(release(newest, listOf(asset(newest, id = "9223372036854775808"))))
        rejectsLatest(release(newest, listOf(asset(newest, size = "0"))))
        rejectsLatest(release(newest, listOf(asset(newest, size = "536870913"))))
        rejectsLatest(release(newest, listOf(asset(newest), asset(newest, name = "other.apk"))))
        rejectsLatest(release(newest, listOf(asset(newest), asset(newest, id = "112"))))
        check(UpdateIndex.digestOffer(listOf(old, release(newest, draft = true)), local)?.manifest?.version?.text == "1.0.0-rc.2")
        rejectsLatest(release(newest, draft = "false"))
        rejectsLatest(release(newest, pre = false))
        reject { UpdateIndex.digestOffer(listOf(release(newest), release(newest)), local) }
        check(UpdateIndex.digestOffer(listOf(release(newest)), checkNotNull(UpdateWire.installed(newest, 9903))) == null)

        val commonBytes = "BuferTURN digest-only inert fixture for android; not an installable package.\n".toByteArray()
        val commonHash = "a14c180f473dcf4e82c8fd0043c006a51b7dfcef5ad87454a83a81a33ac6789e"
        check(commonBytes.size == 77 && UpdateWire.sha256(commonBytes) == commonHash)
        val common = listOf(release("1.0.0-rc.4", draft = true), old,
            release(newest, listOf(asset(newest, "14901", "77", "sha256:$commonHash")), id = "14803"))
        val sharedLocal = checkNotNull(UpdateWire.installed("1.0.0-rc.2", 9902))
        val sharedOffer = checkNotNull(UpdateIndex.digestOffer(common, sharedLocal))
        check(sharedOffer.assetId == 14901L && sharedOffer.releaseId == 14803L && sharedOffer.manifest.sha256 == commonHash)
        val f = File.createTempFile("buferturn-digest", ".bin")
        try {
            UpdateWire.writeVerified(payload.inputStream(), f, accepted.manifest) {}
            UpdateWire.verifyFile(f, accepted.manifest)
            f.writeBytes(payload.copyOf().also { it[0] = (it[0] + 1).toByte() })
            reject { UpdateWire.verifyFile(f, accepted.manifest) }
            reject { UpdateWire.writeVerified(byteArrayOf(1).inputStream(), f, accepted.manifest) {} }
            check(!f.exists())
        } finally { f.delete() }
        println("GitHub digest selection, fail-closed configuration, exact digest and replay tests passed")
    }
}
