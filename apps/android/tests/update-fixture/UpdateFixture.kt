package io.buferturn.app

import android.app.Activity
import android.os.Bundle
import android.widget.TextView
import java.io.File
import java.io.InputStream
import java.security.SecureRandom
import java.util.Base64

// Copied ONLY into the disposable emulator fixture, not a release source set.
internal class LocalFixtureSource(private val context: android.content.Context, private val digest: Boolean = false) : UpdateSource {
    private fun root() = File(context.filesDir, "update-fixture")
    override fun offer(local: UpdateWire.Installed, pin: String): UpdateWire.Offer? {
        if (digest) {
            val index = File(root(), "releases.json")
            if (!index.isFile) throw UpdateRejected("Нет связи с источником обновлений. Повтори позже.")
            return UpdateIndex.digestOffer(StrictUpdateJson.parse(index.readBytes()), local)
        }
        val input = File(root(), "manifest.txt")
        if (!input.isFile) throw UpdateRejected("Нет связи с источником обновлений. Повтори позже.")
        val body = input.readBytes()
        return UpdateWire.Offer(UpdateWire.verify(body, pin, local, "v1.0.0-rc.1-feed.qa.2"), 1)
    }
    override fun readAsset(id: Long, expected: Long, use: (InputStream) -> Unit) {
        require(id == 1L)
        File(root(), "target.apk").inputStream().use(use)
    }
}

class UpdateFixtureProfile : Activity() {
    override fun onCreate(state: Bundle?) {
        super.onCreate(state)
        val view = TextView(this)
        setContentView(view)
        try {
            check(packageName == "io.buferturn.app.updatefixture")
            check(android.os.Build.HARDWARE in listOf("ranchu", "goldfish"))
            val store = Device.vault(this)
            val now = System.currentTimeMillis()
            val marker = "BTQA encrypted updater profile 20261216"
            val endpoint = "https://127.0.0.1:1"
            if (intent.getStringExtra("mode") == "seed") {
                check(store.config() == null && store.list(now).isEmpty())
                fun token() = ByteArray(32).also { SecureRandom().nextBytes(it) }.let {
                    Base64.getUrlEncoder().withoutPadding().encodeToString(it)
                }
                store.pair(endpoint, "dt2." + token() + "." + token())
                store.add(Wire.Payload.text(marker), now)
                view.text = "Fixture synthetic profile seeded"
            } else {
                val pair = store.config() ?: error("missing synthetic pairing")
                val item = store.list(now).single()
                check(pair.base == endpoint && store.get(item, now).bytes.toString(Charsets.UTF_8) == marker)
                view.text = "Fixture synthetic binding and encrypted record survived"
            }
        } catch (_: Exception) { view.text = "Fixture profile check failed" }
    }
}
