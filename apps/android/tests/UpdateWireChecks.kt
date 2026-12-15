package io.buferturn.app

import java.io.File
import java.security.KeyPairGenerator
import java.security.MessageDigest
import java.security.Signature
import java.util.Base64

object UpdateWireChecks {
    @JvmStatic fun main(args: Array<String>) {
        val fixture = File(args.single())
        val local = checkNotNull(UpdateWire.installed("1.0.0-rc.1-feed.qa.1", 9901))
        val shared = File(fixture, "manifest.txt").readBytes()
        val pin = File(fixture, "fixture-key.spki.b64").readText().trim()
        val tag = "v1.0.0-rc.1-feed.qa.2"
        val good = UpdateWire.verify(shared, pin, local, tag)
        check(good.build == 9902L && good.asset == "BuferTURN-1.0.0-rc.1-feed.qa.2-android.apk")
        val payload = File(fixture, "payload.txt").readBytes()
        val path = File.createTempFile("buferturn-update-", ".txt")
        val steps = mutableListOf<Int>()
        UpdateWire.writeVerified(payload.inputStream(), path, good) { steps.add(it) }
        check(path.readBytes().contentEquals(payload) && steps.last() == 100)
        UpdateWire.verifyFile(path, good)
        path.writeBytes(payload.copyOf().also { it[0] = (it[0] + 1).toByte() })
        fun rejects(action: () -> Unit) {
            try { action(); error("Unsafe input was accepted") } catch (_: UpdateRejected) {}
        }
        var installerCalled = false
        rejects { UpdateWire.verifyFile(path, good); installerCalled = true }
        check(!installerCalled)
        rejects { UpdateWire.writeVerified(payload.copyOf(payload.size - 1).inputStream(), path, good) {} }
        check(!path.exists())
        rejects { UpdateWire.writeVerified((payload + byteArrayOf(0)).inputStream(), path, good) {} }
        check(!path.exists())
        rejects { UpdateWire.writeVerified(payload.copyOf().also { it[0] = (it[0] + 1).toByte() }.inputStream(), path, good) {} }
        check(!path.exists())
        rejects { UpdateWire.verify(shared, "", local, tag) }
        rejects { UpdateWire.verify(shared.toString(Charsets.US_ASCII).replace("build=9902", "build=9903").toByteArray(), pin, local, tag) }
        rejects { UpdateWire.verify(shared.toString(Charsets.US_ASCII).replace("\n", "\r\n").toByteArray(), pin, local, tag) }
        rejects { UpdateWire.verify(byteArrayOf(0) + shared, pin, local, tag) }
        rejects { UpdateWire.verify(shared.copyOf(5000), pin, local, tag) }
        rejects { UpdateWire.verify(shared, pin, local, "v1.0.0-rc.1-feed.qa.3") }
        rejects { UpdateWire.verify(shared, pin, local.copy(build = 9902), tag) }
        check(!local.accepts(checkNotNull(UpdateWire.version("1.0.0-rc.2-feed.qa.1"))))
        check(!local.accepts(checkNotNull(UpdateWire.version("1.0.0-feed.qa.2"))))
        check(!local.accepts(checkNotNull(UpdateWire.version("1.0.0"))))
        check(UpdateWire.version("01.1.0") == null && UpdateWire.version("2147483648.0.0") == null)
        check(UpdateWire.version("2147483647.0.0") != null)
        val key = KeyPairGenerator.getInstance("RSA").apply { initialize(3072) }.generateKeyPair()
        val freshPin = Base64.getEncoder().encodeToString(key.public.encoded)
        val original = shared.toString(Charsets.US_ASCII).substringBefore("signature=")
        fun sign(body: String): ByteArray {
            val signed = Signature.getInstance("SHA256withRSA").run {
                initSign(key.private); update(body.toByteArray(Charsets.US_ASCII)); sign()
            }
            return (body + "signature=" + Base64.getEncoder().encodeToString(signed) + "\n").toByteArray(Charsets.US_ASCII)
        }
        UpdateWire.verify(sign(original), freshPin, local, tag)
        for ((wrong, replacement) in listOf(
            "arch=universal" to "arch=arm64",
            "platform=android" to "platform=windows",
            "repo=cveloy102/buferturn-app" to "repo=other/buferturn",
            "repo=cveloy102/buferturn-app" to "repo=cveloy102/buferturn",
            "size=94" to "size=536870913",
            "build=9902" to "build=2147483648",
            "build=9902" to "build=09902",
            "channel=qa" to "channel=stable",
            "asset=BuferTURN-1.0.0-rc.1-feed.qa.2-android.apk" to "asset=../BuferTURN-1.0.0-rc.1-feed.qa.2-android.apk"
        )) rejects { UpdateWire.verify(sign(original.replace(wrong, replacement)), freshPin, local, tag) }
        check(UpdateWire.REPO == "cveloy102/buferturn-app")
        check(UpdateWire.parsePin(pin) != null)
        check(UpdateWire.parsePin(Base64.getEncoder().encodeToString(Base64.getDecoder().decode(pin) + byteArrayOf(0))) == null)
        check(UpdateWire.version("1.0.0-rc.2147483647") != null)
        check(UpdateWire.version("1.0.0-rc.2147483648") == null)
        check(UpdateWire.version("1.0.0-rc.1-feed.qa.2147483647") != null)
        check(UpdateWire.version("1.0.0-foo") == null)
        fun asset(name: String, n: String, state: String = "uploaded", size: Any = UpdateIndex.Num("94")) =
            mapOf("name" to name, "id" to UpdateIndex.Num(n), "state" to state, "size" to size)
        fun release(version: String, assets: List<Map<String, Any>>, pre: Any = true) =
            mapOf("tag_name" to "v$version", "draft" to false, "prerelease" to pre, "assets" to assets)
        val manifest = asset(UpdateWire.MANIFEST_NAME, "100")
        val apk2 = asset("BuferTURN-1.0.0-rc.1-feed.qa.2-android.apk", "200")
        val apk3 = asset("BuferTURN-1.0.0-rc.1-feed.qa.3-android.apk", "300")
        val old = release("1.0.0-rc.1-feed.qa.2", listOf(manifest, apk2))
        val next = "1.0.0-rc.1-feed.qa.3"
        check(UpdateIndex.candidate(listOf(old, release(next, listOf(manifest, apk3))), local)?.apk?.id == 300L)
        check(UpdateIndex.candidate(listOf(release(next, listOf(asset("only-linux.tar.gz", "301"))), old), local)?.apk?.id == 200L)
        rejects { UpdateIndex.candidate(listOf(release(next, listOf(apk3)), old), local) }
        rejects { UpdateIndex.candidate(listOf(release(next, listOf(manifest)), old), local) }
        rejects { UpdateIndex.candidate(listOf(release(next, listOf(manifest, apk3 + ("id" to UpdateIndex.Num("100")))), old), local) }
        rejects { UpdateIndex.candidate(listOf(release(next, listOf(manifest, apk3 + ("state" to "new"))), old), local) }
        rejects { UpdateIndex.candidate(listOf(release(next, listOf(manifest, apk3), pre = "true"), old), local) }
        rejects { UpdateIndex.candidate(listOf(release(next, listOf(manifest, apk3), pre = false), old), local) }
        rejects { UpdateIndex.candidate(listOf(release(next, listOf(manifest, apk3, apk3)), old), local) }
        rejects { UpdateIndex.candidate(listOf(release(next, listOf(manifest, apk3 + ("size" to "94"))), old), local) }
        rejects { UpdateIndex.candidate(listOf(release(next, listOf(manifest, apk3 + ("id" to UpdateIndex.Num("9223372036854775808")))), old), local) }
        rejects { UpdateIndex.candidate(listOf(old, old), local) }
        check(UpdateIndex.redirect(listOf("https://release-assets.githubusercontent.com/asset?signature=fixture")).host == "release-assets.githubusercontent.com")
        for (target in listOf("https://release-assets.githubusercontent.com", "https://release-assets.githubusercontent.com//asset",
            "https://evil.example/asset", "http://release-assets.githubusercontent.com/asset",
            "https://evil@release-assets.githubusercontent.com/asset", "https://release-assets.githubusercontent.com/asset#frag",
            "https://release-assets.githubusercontent.com/a%5Cb", "https://release-assets.githubusercontent.com/" + "x".repeat(8192))) {
            rejects { UpdateIndex.redirect(listOf(target)) }
        }
        rejects { UpdateIndex.redirect(listOf("https://release-assets.githubusercontent.com/a", "https://release-assets.githubusercontent.com/b")) }
        println("Android update wire, newest-complete releases, scoped redirects and pre-installer tamper guard passed")
    }
}
