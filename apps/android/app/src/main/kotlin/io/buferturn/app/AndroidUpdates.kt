package io.buferturn.app

import android.app.Activity
import android.app.AlertDialog
import android.content.ClipData
import android.content.Intent
import android.net.Uri
import android.os.Handler
import android.os.Looper
import android.provider.Settings
import android.text.InputFilter
import android.text.InputType
import android.view.View
import android.view.inputmethod.EditorInfo
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.ProgressBar
import java.io.File
import java.util.concurrent.Executors

internal class AndroidUpdates(
    private val host: Activity,
    private val showDialog: (AlertDialog) -> Unit,
    private val changed: () -> Unit,
    private val source: () -> UpdateSource = { GitHubUpdates() },
    private val digestSource: () -> UpdateSource = { GitHubUpdates(digestMode = true) },
) {
    private companion object {
        val worker = Executors.newSingleThreadExecutor()
        const val DAY = 24 * 60 * 60 * 1000L
        const val READ = Intent.FLAG_GRANT_READ_URI_PERMISSION
    }
    private val main = Handler(Looper.getMainLooper())
    private val prefs = host.getSharedPreferences("update-checks", Activity.MODE_PRIVATE)
    private fun resource(name: String) = host.resources.getIdentifier(name, "string", host.packageName)
        .takeIf { it != 0 }?.let(host::getString)?.trim().orEmpty()
    private val pin = resource("update_rsa_spki")
    private val mode = resource("update_mode")
    private fun selectedSource() = if (mode == UpdateWire.DIGEST_MODE) digestSource() else source()
    private val local = try { UpdateApk.installed(host) } catch (_: Exception) { null }
    val enabled = UpdateWire.enables(mode, resource("update_repository"), pin, resource("update_channel"),
        resource("update_build"), local)
    private var request = 0
    private var panel: AlertDialog? = null
    private var redraw: (() -> Unit)? = null
    private var activeJob = false
    private var foreground = false
    private var installEpoch = 0
    private var destroyed = false
    private var checked = false
    private var offer: UpdateWire.Offer? = null
    private var ready: File? = null
    private var grant: Uri? = null
    private var progress: Int? = null
    private var message = ""
    private var retryDownload = false
    val installedLabel get() = local?.let { "Текущая версия " + it.version.text } ?: "Текущая версия: не определена"
    val version get() = offer?.manifest?.version?.text

    fun onResume() {
        foreground = true
        if (!enabled || destroyed || activeJob) return
        val now = System.currentTimeMillis()
        val last = prefs.getLong("last", 0)
        if (last > now || now - last >= DAY) check()
    }

    fun onPause() { foreground = false; installEpoch++ }

    fun close() {
        destroyed = true
        request++

        if (grant == null) ready?.delete()
        main.removeCallbacksAndMessages(null)
    }

    fun onInstallerResult(result: Int) {
        grant?.let { host.revokeUriPermission(it, READ) }
        grant = null
        ready?.delete()
        ready = null
        if (result != Activity.RESULT_OK) message = "Установка не завершена. Текущая версия и данные не изменены."
        update()
    }

    private fun update() {
        if (destroyed) return
        changed()
        redraw?.invoke()
    }

    fun panel() {
        if (!enabled || destroyed) return
        val box = LinearLayout(host).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(host.dp(16), host.dp(8), host.dp(16), host.dp(12))
            importantForAutofill = View.IMPORTANT_FOR_AUTOFILL_NO_EXCLUDE_DESCENDANTS
        }
        val title = host.label("", 20, INK, true)
        val body = host.label("", 14, MUTED).apply { accessibilityLiveRegion = View.ACCESSIBILITY_LIVE_REGION_POLITE }
        val bar = ProgressBar(host, null, android.R.attr.progressBarStyleHorizontal).apply { max = 100 }
        val controls = LinearLayout(host).apply { orientation = LinearLayout.VERTICAL }
        box.add(title)
        box.add(body, 5)
        box.add(bar, 6)
        box.add(controls, 10)
        val scroll = android.widget.ScrollView(host).apply { addView(box) }
        val next = AlertDialog.Builder(host).setView(scroll).setNegativeButton("Закрыть", null).create()
        panel = next
        redraw = {
            if (panel === next && next.isShowing) {
                title.text = "Обновления BuferTURN"
                val from = local?.version?.text.orEmpty()
                val versions = version?.let { "Сейчас $from · доступна $it" } ?: "Сейчас $from"
                body.text = when {
                    progress != null -> "Загрузка: " + progress + "%"
                    activeJob -> "Проверяем обновление…"
                    message.isNotEmpty() -> message
                    ready != null -> "APK проверен. Установка заменит только этот BuferTURN и сохранит его данные."
                    offer != null -> "Найдена более новая версия. Сначала проверим подпись и файл APK."
                    checked -> "Подходящих новых версий нет."
                    else -> "Проверка публичных выпусков GitHub без входа и передачи данных аккаунта."
                }
                body.text = versions + "\n" + body.text
                bar.visibility = if (activeJob) View.VISIBLE else View.GONE
                bar.isIndeterminate = progress == null
                progress?.let { bar.progress = it }
                val state = (if (activeJob) "busy" else if (ready != null) "ready" else if (offer != null) "offer"
                    else "idle") + (if (retryDownload) ":retry" else "")
                if (controls.tag != state) {
                    controls.tag = state
                    controls.removeAllViews()
                    when {
                        activeJob -> Unit
                        ready != null -> controls.add(host.button("Установить", true, ::install))
                        offer != null -> controls.add(host.button(if (retryDownload) "Повторить загрузку" else "Скачать и проверить", true, ::download))
                        else -> controls.add(host.button(if (checked) "Проверить ещё раз" else "Проверить", true, ::check))
                    }
                }
            }
        }
        showDialog(next)
        update()
    }

    private fun check() {
        if (activeJob || !enabled || ready != null || grant != null) return
        val id = ++request
        activeJob = true
        message = ""
        retryDownload = false
        prefs.edit().putLong("last", System.currentTimeMillis()).apply()
        update()
        worker.execute {
            val result = runCatching {
                val local = UpdateApk.installed(host) ?: throw UpdateRejected("Не удалось определить установленную версию.")
                selectedSource().offer(local, pin)
            }
            main.post {
                if (destroyed || id != request) return@post
                activeJob = false
                checked = true
                result.onSuccess { offer = it }.onFailure {
                    offer = null
                    message = error(it)
                }
                update()
            }
        }
    }

    private fun download() {
        val selected = offer ?: return

        if (activeJob || ready != null || grant != null) return
        val id = ++request
        activeJob = true
        retryDownload = false
        progress = 0
        message = ""
        update()
        worker.execute {
            val result = runCatching {
                val dir = UpdateApk.cache(host)
                if (!dir.isDirectory && !dir.mkdirs()) throw UpdateRejected("Недоступно место для загрузки.")
                val partial = File.createTempFile("buferturn-", ".part", dir)
                val apk = File(dir, partial.nameWithoutExtension + ".apk")
                try {
                    val local = UpdateApk.installed(host) ?: throw UpdateChanged()
                    val release = selectedSource()
                    if (release.offer(local, pin) != selected) throw UpdateChanged()
                    release.readAsset(selected.assetId, selected.manifest.size) { input ->
                        UpdateWire.writeVerified(input, partial, selected.manifest) { int ->
                            main.post {
                                if (!destroyed && request == id) { progress = int; update() }
                            }
                        }
                    }
                    if (apk.exists() || !partial.renameTo(apk)) throw UpdateRejected("Не удалось сохранить APK.")
                    UpdateApk.verify(host, apk, selected.manifest)
                    apk
                } catch (error: Exception) { apk.delete(); throw error }
                finally { partial.delete() }
            }
            main.post {
                if (destroyed || id != request) { result.getOrNull()?.delete(); return@post }
                progress = null
                activeJob = false
                result.onSuccess { ready = it }.onFailure {
                    message = error(it)
                    if (it is UpdateChanged) offer = null
                    else retryDownload = true
                }
                update()
            }
        }
    }

    @Suppress("DEPRECATION")
    private fun install() {
        val apk = ready ?: return
        val target = offer?.manifest ?: return
        if (!foreground || activeJob || grant != null || destroyed || host.isFinishing) return
        if (!host.packageManager.canRequestPackageInstalls()) {
            message = "Разреши этому BuferTURN установку в настройках Android, вернись и снова нажми «Установить»."
            update()
            try {
                host.startActivity(Intent(Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES, Uri.parse("package:" + host.packageName)))
            } catch (_: RuntimeException) {
                message = "Не удалось открыть разрешение на установку в Android."
                update()
            }
            return
        }
        val attempt = ++request
        val epoch = installEpoch
        activeJob = true
        message = ""
        update()
        worker.execute {
            val validated = runCatching {
                val parent = UpdateApk.cache(host).canonicalFile
                if (apk.canonicalFile.parentFile != parent || !UpdateApk.nameFormat.matches(apk.name)) {
                    throw UpdateRejected("Файл APK недоступен. Скачай его заново.")
                }
                UpdateWire.verifyFile(apk, target)
                UpdateApk.verify(host, apk, target)
            }
            main.post {
                if (destroyed || attempt != request) return@post
                activeJob = false
                validated.onFailure {
                    ready = null
                    apk.delete()
                    message = error(it)
                    retryDownload = true
                }.onSuccess {
                    if (foreground && epoch == installEpoch && ready === apk && !host.isFinishing &&
                        host.packageManager.canRequestPackageInstalls() && panel?.isShowing == true) {
                        sendToInstaller(apk)
                    } else {
                        message = "Подтверди установку снова."
                    }
                }
                update()
            }
        }
    }

    @Suppress("DEPRECATION")
    private fun sendToInstaller(apk: File) {
        val content = Uri.Builder().scheme("content").authority(host.packageName + ".update").appendPath(apk.name).build()
        try {
            val intent = Intent(Intent.ACTION_INSTALL_PACKAGE, content)
                .putExtra(Intent.EXTRA_RETURN_RESULT, true)
                .addFlags(READ)
            intent.clipData = ClipData.newRawUri("BuferTURN APK", content)
            host.startActivityForResult(intent, INSTALL_RESULT)
            grant = content
            panel?.dismiss()
        } catch (_: RuntimeException) {
            host.revokeUriPermission(content, READ)
            message = "Не удалось открыть системный установщик Android."
            update()
        }
    }

    private fun error(error: Throwable): String =
        (error as? UpdateRejected)?.message ?: "Не удалось проверить обновление. Попробуй снова."
}

internal const val INSTALL_RESULT = 11
