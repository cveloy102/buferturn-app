package io.buferturn.app

import android.app.Activity
import android.app.AlertDialog
import android.content.ClipData
import android.content.ClipboardManager
import android.content.Intent
import android.graphics.Color
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.os.PersistableBundle
import android.text.InputFilter
import android.text.InputType
import android.view.Gravity
import android.view.View
import android.view.WindowInsets
import android.view.WindowManager
import android.view.inputmethod.EditorInfo
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.ListView
import android.widget.ScrollView
import android.widget.TextView
import android.widget.Toast
import io.buferturn.app.Wire.Enrollment
import io.buferturn.app.Wire.Item
import io.buferturn.app.Wire.MAX
import io.buferturn.app.Wire.PNG
import io.buferturn.app.Wire.Pair as RelayPair
import io.buferturn.app.Wire.Payload
import io.buferturn.app.Wire.TEXT
import io.buferturn.app.Wire.TTL
import io.buferturn.app.Wire.hasCode
import java.io.IOException
import java.util.concurrent.Executors

/**
 * One shared feed. The app doesn't observe the Android clipboard: only a focused explicit paste
 * reads it, and only explicit copy writes it. Networking stops scheduling when the Activity leaves
 * the foreground. An already authorised request uses the old immutable credential and is discarded
 * in the UI if the group/lifecycle has changed.
 */
class MainActivity : Activity() {
    private companion object {
        val storeWorker = Executors.newSingleThreadExecutor()
        val feedWorker = Executors.newSingleThreadExecutor()
        val previewWorker = Executors.newFixedThreadPool(2)
        @Volatile var currentCache: FeedCache? = null
        const val SAVE_PNG = 10
    }

    private data class Configuration(val vault: Vault, val credential: RelayPair?, val paused: Boolean, val damaged: Boolean,
        val saved: CachedFeed?, val restored: Map<String, FeedPreview>)
    private data class Snapshot(val items: List<Item>, val credential: RelayPair)
    private data class Document(val payload: Payload, val item: Item, val group: RelayPair?)
    // Pairing is deliberately process-local: no Bundle, Intent, saved state or clipboard access.
    private class PairingDraft(val address: String, val code: String, val device: String?, val codeFocused: Boolean)
    private class Form(val owner: AlertDialog, val address: EditText, val code: EditText)
    private class Draft(val share: Intent?, val document: Document?, val pairing: PairingDraft?)
    private class InviteRejected : IOException()
    private class UnreadableImage : IOException()
    private class UserLeft : IOException()

    private val ui = Handler(Looper.getMainLooper())
    private var vault: Vault? = null
    private var pair: RelayPair? = null
    private var paused = false
    private var loading = true
    private var online = false
    private var polled = false
    private var polling = false
    private var immediatePoll = false
    private var busy = false
    @Volatile private var inSettings = false
    private var storageError = false
    private var event = ""
    @Volatile private var resumed = false
    @Volatile private var generation = 0
    @Volatile private var feedEpoch = 0
    private val expire = Runnable { expireRows() }
    private var items = emptyList<Item>()
    private val previews = LinkedHashMap<String, kotlin.Pair<Item, FeedPreview>>()
    private val previewJobs = mutableSetOf<String>()
    private val failedPreviews = mutableSetOf<String>()
    private var pendingShare: Intent? = null
    private var pendingCopy: (() -> Unit)? = null
    private var saving: Document? = null
    private var dialog: AlertDialog? = null
    private var shareDialog: AlertDialog? = null
    private var form: Form? = null
    private var pairingDraft: PairingDraft? = null

    private lateinit var shell: LinearLayout
    private lateinit var banner: TextView
    private lateinit var empty: TextView
    private lateinit var help: TextView
    private lateinit var updater: AndroidUpdates
    private lateinit var updateBanner: TextView
    private lateinit var primary: TextView
    private lateinit var list: ListView
    private lateinit var rows: FeedAdapter
    private val pulse = Runnable { poll() }
    private var lastPoll = 0L
    private var restoreId: String? = null
    private var restoreY = 0
    private lateinit var settingsControl: View

    override fun onSaveInstanceState(outState: Bundle) {
        super.onSaveInstanceState(outState)
        val first = list.getChildAt(0)
        outState.putString("anchorId", first?.tag as? String ?: restoreId)
        outState.putInt("anchorY", first?.top ?: restoreY)
    }

    override fun onRetainNonConfigurationInstance(): Any = Draft(pendingShare, saving, pairingDraft)

    @Suppress("DEPRECATION")
    override fun onCreate(state: Bundle?) {
        super.onCreate(state)
        restoreId = state?.getString("anchorId")
        restoreY = state?.getInt("anchorY") ?: 0
        val old = lastNonConfigurationInstance as? Draft
        saving = old?.document
        pairingDraft = old?.pairing
        pendingShare = old?.share
        if (old == null && state == null && intent.flags and Intent.FLAG_ACTIVITY_LAUNCHED_FROM_HISTORY == 0) {
            acceptShare(intent)
        }
        stripIntent()
        updater = AndroidUpdates(this, { show(it, settings = true) }, ::renderUpdateBanner)
        buildScreen()
        // Keep the launch window until local state is ready, never wait for the relay.
        val deadline = android.os.SystemClock.uptimeMillis() + 350
        shell.viewTreeObserver.addOnPreDrawListener(object : android.view.ViewTreeObserver.OnPreDrawListener {
            override fun onPreDraw(): Boolean {
                if (loading && android.os.SystemClock.uptimeMillis() < deadline) return false
                shell.viewTreeObserver.removeOnPreDrawListener(this)
                return true
            }
        })
        loadVault()
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        if (intent.action == Intent.ACTION_SEND) {
            cancelDeferredCopy()
            inSettings = false
            dialog?.dismiss()
            acceptShare(intent)
            offerShare()
        }
        stripIntent()
    }

    override fun onResume() {
        super.onResume()
        resumed = true
        expireRows()
        if (online) invalidateVisibleRows()
        updater.onResume()
        resumePairing()
        schedulePoll(immediate = !polled || android.os.SystemClock.elapsedRealtime() - lastPoll >= FOREGROUND_POLL_MS)
        offerShare()
    }

    override fun onPause() {
        rememberPosition()
        ui.removeCallbacks(expire)
        updater.onPause()
        resumed = false
        cancelDeferredCopy()
        ui.removeCallbacks(pulse)
        super.onPause()
    }

    override fun onStop() {
        // Switching to another app to fetch the second field must not lose the first.
        val current = form
        if (!isFinishing && current != null && dialog === current.owner && current.owner.isShowing) {
            pairingDraft = PairingDraft(current.address.text.toString(), current.code.text.toString(),
                pair?.digest, current.code.hasFocus())
        }
        dialog?.dismiss()
        inSettings = false
        super.onStop()
    }

    override fun onDestroy() {
        ui.removeCallbacksAndMessages(null)
        updater.close()
        super.onDestroy()
    }

    override fun onWindowFocusChanged(focused: Boolean) {
        super.onWindowFocusChanged(focused)
        if (focused && resumed) {
            val next = pendingCopy
            pendingCopy = null
            next?.invoke()
        }
    }

    private fun active() = resumed && !isDestroyed && !isFinishing
    private fun stripIntent() = setIntent(Intent(this, MainActivity::class.java))
    private fun acceptShare(input: Intent) {
        if (input.action == Intent.ACTION_SEND) pendingShare = input
    }
    private fun now() = System.currentTimeMillis()
    private fun cancelDeferredCopy() { generation++; pendingCopy = null }
    private fun present(message: String) {
        event = message
        render()
    }
    private fun notice(message: String) {
        if (active()) Toast.makeText(this, message, Toast.LENGTH_SHORT).show()
    }

    private fun buildScreen() {
        shell = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setBackgroundColor(PAPER)
            setPadding(dp(12), dp(12), dp(12), dp(6))
            importantForAutofill = View.IMPORTANT_FOR_AUTOFILL_NO_EXCLUDE_DESCENDANTS
            if (Build.VERSION.SDK_INT >= 29) importantForContentCapture = View.IMPORTANT_FOR_CONTENT_CAPTURE_NO_EXCLUDE_DESCENDANTS
        }
        val safe = LinearLayout(this).apply { setBackgroundColor(PAPER); addView(shell, FILL, FILL) }
        if (Build.VERSION.SDK_INT >= 35) safe.setOnApplyWindowInsetsListener { view, insets ->
            val edges = insets.getInsets(WindowInsets.Type.systemBars() or WindowInsets.Type.displayCutout() or WindowInsets.Type.ime())
            view.setPadding(edges.left, edges.top, edges.right, edges.bottom)
            insets
        }
        val header = LinearLayout(this).apply { gravity = Gravity.CENTER_VERTICAL }
        header.addView(brandHeader(), LinearLayout.LayoutParams(0, WRAP, 1f))
        val menu = button("⋮") { showSettings() }.apply {
            contentDescription = "Настройки и устройство"
            setTextSize(24f)
            background = ripple(Color.TRANSPARENT)
        }
        settingsControl = menu
        header.addView(menu, LinearLayout.LayoutParams(dp(48), dp(48)))
        shell.add(header)
        help = label("Общая лента · для устройств этой группы", 13, MUTED)
        shell.add(help, 1)
        updateBanner = button("Обновление BuferTURN") { updater.panel() }.apply { visibility = View.GONE }
        shell.add(updateBanner, 5)
        primary = button("Вставить из буфера", true) { mainAction() }.apply {
            typeface = inter("inter_medium")
            setTextSize(14f)
        }
        shell.add(primary, 7)
        banner = label("", 13, INK).apply {
            setPadding(dp(10), dp(6), dp(10), dp(6))
            background = shape(ERROR_BG, 8)
            accessibilityLiveRegion = View.ACCESSIBILITY_LIVE_REGION_POLITE
            visibility = View.GONE
        }
        shell.add(banner, 5)
        rows = FeedAdapter(this, ::previewFor, ::openRow, ::rowActions) { copyItem(it, shared = true) }
        list = ListView(this).apply {
            adapter = rows
            divider = android.graphics.drawable.ColorDrawable(PAPER)
            dividerHeight = dp(4)
            itemsCanFocus = true
            isVerticalScrollBarEnabled = false
            setPadding(0, dp(9), 0, dp(5))
            clipToPadding = false
            contentDescription = "Общая лента"
        }
        empty = label("", 15, MUTED).apply {
            gravity = Gravity.TOP or Gravity.CENTER_HORIZONTAL
            setPadding(dp(14), dp(24), dp(14), dp(6))
            accessibilityLiveRegion = View.ACCESSIBILITY_LIVE_REGION_POLITE
        }
        shell.addView(list, LinearLayout.LayoutParams(FILL, 0, 1f))
        shell.addView(empty, LinearLayout.LayoutParams(FILL, 0, 1f))
        list.emptyView = empty
        setContentView(safe)
        render()
    }

    private fun renderUpdateBanner() {
        if (!::updateBanner.isInitialized) return
        val version = updater.version
        updateBanner.visibility = if (version != null) View.VISIBLE else View.GONE
        if (version != null) updateBanner.text = "Обновить до $version"
    }

    private fun render() {
        if (isDestroyed) return
        val linked = pair != null
        primary.text = when {
            storageError -> "Повторить"
            !linked -> "Подключить устройство"
            paused -> "Обмен на паузе · настройки"
            else -> "Вставить из буфера"
        }
        primary.isEnabled = !loading && !busy
        primary.visibility = if (loading) View.GONE else View.VISIBLE
        primary.contentDescription = if (linked && !paused) "Вставить из буфера в общую ленту" else null
        help.visibility = if (linked && !paused) View.VISIBLE else View.GONE
        // An earlier paste error must not hide a later network outage. With an empty feed the
        // empty state below already announces that the relay is unreachable.
        val offline = linked && !paused && polled && !online && previews.isNotEmpty()
        val warning = if (offline) {
            val status = "Нет связи. Показаны последние доступные записи."
            if (event.isEmpty()) status else status + "\n" + event
        } else event
        banner.visibility = if (warning.isEmpty()) View.GONE else View.VISIBLE
        if (banner.text.toString() != warning) banner.text = warning
        val body = when {
            loading -> "Открываем ленту…"
            storageError -> "Защищённое хранилище недоступно. Разблокируй телефон и попробуй снова."
            paused -> "Пауза включена. Передача и чтение буфера отключены."
            !linked -> "Введи адрес и одноразовый код ct2 от администратора группы."
            !polled -> "Загружаем ленту…"
            !online -> "Нет связи с ретранслятором."
            else -> "Пока пусто. Вставь текст или картинку, чтобы добавить первую запись."
        }
        if (empty.text.toString() != body) empty.text = body
        refreshRows()
    }

    private fun refreshRows() {
        val available = if (online) items else items.filter { previews.containsKey(it.id) }
        val visible = visibleFeed(available) { item ->
            val cached = previews[item.id]
            if (cached != null && sameEntry(cached.first, item)) cached.second.fullKey else null
        }
        // Deduplication and reconnecting may insert/remove rows above the viewport.
        val first = list.getChildAt(0)
        val anchor = first?.tag as? String
        val top = first?.top ?: 0
        val previous = rows.indexOf(anchor)
        rows.setItems(visible)
        val index = rows.indexOf(anchor)
        if (index >= 0 && index != previous && (previous > 0 || top < 0)) {
            list.setSelectionFromTop(index, top - list.paddingTop)
        }
    }

    private fun mainAction() {
        event = ""
        when {
            loading || busy -> return
            storageError -> loadVault()
            pair == null || paused -> showSettings()
            else -> pasteClipboard()
        }
    }

    // Only storeWorker mutates the cache. Discard work from old sessions.
    private fun cacheFor(group: RelayPair?) = currentCache?.takeIf { it.group === group }

    private fun persist(block: (FeedCache) -> Unit) {
        val cache = cacheFor(pair) ?: return
        storeWorker.execute {
            if (cache === currentCache) runCatching { block(cache) }
        }
    }

    private fun rememberPosition() {
        val first = list.getChildAt(0) ?: return
        val id = first.tag as? String ?: return
        val top = first.top
        persist { it.position(id, top) }
    }

    private fun expireRows() {
        ui.removeCallbacks(expire)
        if (!active() || items.isEmpty()) return
        val next = sharedFeed(items, now())
        if (!sameFeed(items, next)) replaceItems(next)
        scheduleExpiry()
    }

    private fun scheduleExpiry() {
        ui.removeCallbacks(expire)
        val oldest = items.lastOrNull() ?: return
        if (active()) ui.postDelayed(expire, (oldest.createdAt + TTL - now()).coerceAtLeast(1))
    }

    private fun openCache(store: Vault, group: RelayPair?): CachedFeed? {
        currentCache = null
        return runCatching {
            val disk = store.feedCache()
            if (group == null) {
                disk.pruneCache(emptySet())
                null
            } else {
                val cache = FeedCache(disk, group)
                currentCache = cache
                cache.restore(now())
            }
        }.getOrNull()
    }

    private fun loadVault() {
        loading = true
        storageError = false
        render()
        runJob(null, "Не удалось открыть хранилище", {
            val store = Device.vault(this)
            var damaged = false
            val config = try { store.config() } catch (_: Exception) { damaged = true; null }
            val paused = store.paused()
            val saved = openCache(store, config)?.takeUnless { paused }
            val restored = saved?.tiles.orEmpty().mapNotNull { (id, tile) ->
                runCatching {
                    val bitmap = if (tile.kind == PNG) Images.decode(tile.png, true, 96) else null
                    id to FeedPreview(tile.caption, bitmap, tile.kind, tile.links, tile.fullKey)
                }.getOrNull()
            }.toMap()
            storeWorker.execute { runCatching { Device.clipboardVault(applicationContext).list(now()) } }
            Configuration(store, config, paused, damaged, saved, restored)
        }, onFailure = {
            loading = false
            storageError = true
        }) { config ->
            vault = config.vault
            pair = config.credential
            paused = config.paused
            config.saved?.let { saved ->
                items = sharedFeed(saved.items, now())
                for (item in items) config.restored[item.id]?.let { tile -> previews[item.id] = item to tile }
                refreshRows()
                val index = rows.indexOf(restoreId ?: saved.anchor)
                val top = if (restoreId != null) restoreY else saved.offset
                if (index >= 0) list.setSelectionFromTop(index, top - list.paddingTop)
                if (index >= 0) restoreId = null
                scheduleExpiry()
            }
            if (config.damaged) event = "Подключение не прочитано. Введи адрес и код заново."
            loading = false
            schedulePoll(immediate = true)
        }
    }

    private fun schedulePoll(immediate: Boolean = false) {
        ui.removeCallbacks(pulse)
        if (!active() || pair == null || paused || inSettings) return
        if (polling) {
            immediatePoll = immediatePoll || immediate
            return
        }
        ui.postDelayed(pulse, if (immediate) 0 else FOREGROUND_POLL_MS)
    }

    private fun poll() {
        val group = pair ?: return
        if (!active() || paused || inSettings || polling) return
        polling = true
        lastPoll = android.os.SystemClock.elapsedRealtime()
        val scope = feedEpoch
        feedWorker.execute {
            val result = runCatching {
                if (!resumed || inSettings || scope != feedEpoch) throw UserLeft()
                snapshot(group)
            }
            runOnUiThread {
                polling = false
                val advance = immediatePoll
                immediatePoll = false
                val error = result.exceptionOrNull()
                if (error != null && !isDestroyed && revokeIfNeeded(group, error)) return@runOnUiThread
                if (active() && !inSettings && !paused && pair === group && scope == feedEpoch) {
                    result.onSuccess { applySnapshot(it) }.onFailure { error ->
                        if (error !is UserLeft) {
                            polled = true
                            online = false
                            expireRows()
                            render()
                        }
                    }
                }
                schedulePoll(immediate = advance || (active() && !inSettings && !paused && scope != feedEpoch))
            }
        }
    }

    private fun snapshot(group: RelayPair): Snapshot {
        val at = now()
        val server = Device.snapshot(Relay(group).snapshot(), at)
        return Snapshot(sharedFeed(server, at), group)
    }

    private fun applySnapshot(snapshot: Snapshot) {
        if (snapshot.credential !== pair) return
        val reconnect = !online
        polled = true
        online = true
        val retry = failedPreviews.isNotEmpty()
        failedPreviews.clear()
        replaceItems(sharedFeed(snapshot.items, now()))
        scheduleExpiry()
        if (reconnect || retry) invalidateVisibleRows()
    }

    private fun replaceItems(next: List<Item>) {
        val valid = next.associateBy { it.id }
        previews.entries.removeIf { (id, value) -> valid[id]?.let { !sameEntry(value.first, it) } ?: true }
        if (!sameFeed(items, next)) {
            if (items.isNotEmpty()) {
                val previous = items.mapTo(hashSetOf()) { it.id }
                rows.animateAdditions(next.map { it.id }.filterNot { it in previous })
            }
            persist { it.sync(next) }
            val first = list.getChildAt(0)
            val atTop = list.firstVisiblePosition == 0 && (first?.top ?: 0) >= 0
            val anchor = restoreId ?: if (atTop) null else first?.tag as? String
            val y = if (restoreId != null) restoreY else first?.top ?: 0
            items = next
            render()
            val index = rows.indexOf(anchor)
            if (index >= 0) list.setSelectionFromTop(index, y - list.paddingTop)
            else if (atTop) list.setSelection(0)
            restoreId = null
        } else {
            render()
        }
    }

    private fun clearPreviews() {
        previews.clear()
        previewJobs.clear()
        failedPreviews.clear()
        rows.setItems(emptyList())
    }

    private fun previewFor(item: Item): FeedPreview? {
        val current = previews[item.id]
        if (current != null && sameEntry(item, current.first)) return current.second
        val group = pair ?: return null
        if (!active() || !online || paused || inSettings || item.id in failedPreviews || !previewJobs.add(item.id)) return null
        val scope = feedEpoch
        previewWorker.execute {
            val result = runCatching {
                if (!resumed || inSettings || scope != feedEpoch) throw UserLeft()
                val cache = cacheFor(group)
                val local = cache?.read(item, now())
                val data = local ?: Relay(group).fetch(item)
                val tile = if (data.kind == PNG) FeedPreview("Изображение", Images.decode(data.bytes, true, 96), PNG)
                else textTile(data)
                val key = payloadKey(data.kind, data.bytes)
                if (cache != null && scope == feedEpoch) {
                    storeWorker.execute {
                        if (currentCache === cache && scope == feedEpoch) runCatching {
                            val bytes = java.io.ByteArrayOutputStream()
                            tile.bitmap?.compress(android.graphics.Bitmap.CompressFormat.PNG, 100, bytes)
                            cache.put(item, if (local == null) data else null,
                                CachedTile(tile.caption, tile.kind, tile.links, key, bytes.toByteArray()))
                        }
                    }
                }
                tile.copy(fullKey = key)
            }
            runOnUiThread {
                if (scope != feedEpoch || group !== pair || isDestroyed) return@runOnUiThread
                previewJobs.remove(item.id)
                val failure = result.exceptionOrNull()
                if (failure != null && revokeIfNeeded(group, failure)) return@runOnUiThread
                if (paused || items.none { sameEntry(it, item) }) return@runOnUiThread
                result.onSuccess {
                    previews[item.id] = item to it
                    refreshRows()
                    invalidateVisibleRows(item.id)
                }.onFailure {
                    if (it !is UserLeft) failedPreviews.add(item.id)
                }
            }
        }
        return null
    }

    private fun invalidateVisibleRows(id: String? = null) {
        for (i in 0 until list.childCount) {
            val child = list.getChildAt(i) as? FeedRow ?: continue
            if (id != null && child.tag != id) continue
            val item = rows.entryAt(list.firstVisiblePosition + i) ?: continue
            if (child.tag == item.id && (id != null || previews[item.id] == null)) rows.bind(child, item)
        }
    }

    private fun revokeIfNeeded(group: RelayPair?, problem: Throwable): Boolean {
        if (group == null || group !== pair || problem !is Relay.Status || problem.code != 401) return false
        val store = vault
        storeWorker.execute {
            try {
                val stored = store?.config()
                if (stored != null && stored.base == group.base && stored.token == group.token) {
                    openCache(store, null)
                    store.disconnect()
                }
            } catch (_: Exception) {}
        }
        changeGroup(null)
        event = "Доступ отозван или код изменён. Подключи устройство по новому коду."
        render()
        return true
    }

    private fun changeGroup(next: RelayPair?) {
        ui.removeCallbacks(expire)
        restoreId = null
        pairingDraft = null
        dialog?.dismiss()
        saving = null
        cancelDeferredCopy()
        feedEpoch++
        pair = next
        items = emptyList()
        online = false
        polled = false
        clearPreviews()
        schedulePoll(immediate = true)
    }

    private fun <T> runJob(
        group: RelayPair?,
        failure: String,
        work: () -> T,
        onFailure: () -> Unit = {},
        done: (T) -> Unit,
    ) {
        if (busy) return
        busy = true
        render()
        storeWorker.execute {
            val result = runCatching { work() }
            runOnUiThread {
                busy = false
                if (isDestroyed || isFinishing) return@runOnUiThread
                result.onSuccess(done).onFailure { problem ->
                    onFailure()
                    if (problem is Exception && problem !is UserLeft && !revokeIfNeeded(group, problem)) {
                        event = when (problem) {
                            is InviteRejected -> "Код уже использован, отозван или истёк."
                            is UnreadableImage -> "Картинку не удалось прочитать. Открой её в исходном приложении и выбери «Поделиться»."
                            else -> Feedback.error(problem, failure)
                        }
                    }
                }
                render()
                resumePairing()
                offerShare()
            }
        }
    }

    private fun pasteClipboard() {
        if (!active() || !hasWindowFocus() || paused || pair == null) return
        try {
            val data = getSystemService(ClipboardManager::class.java).primaryClip
            when {
                data == null || data.itemCount == 0 -> present("Буфер пуст. Скопируй текст или изображение.")
                sensitive(data.description) -> present("Приватная запись. В общую ленту её не добавляем.")
                else -> {
                    val first = data.getItemAt(0)
                    if (first.uri != null && data.description.hasMimeType("image/*")) publish(null, first.uri)
                    else publish(first.text, null)
                }
            }
        } catch (_: RuntimeException) {
            present("Android не дал прочитать буфер. Попробуй «Поделиться → BuferTURN» в приложении-источнике.")
        }
    }

    private fun offerShare() {
        val incoming = pendingShare ?: return
        if (!active() || busy || loading || inSettings || shareDialog?.isShowing == true) return
        if (paused || pair == null || storageError) {
            pendingShare = null
            present(if (paused) "Обмен на паузе. Возобнови его в настройках и поделись снова."
                else "Сначала подключи устройство. Затем поделись записью снова.")
            return
        }
        if (sensitive(incoming.clipData?.description)) {
            pendingShare = null
            present("Приватная запись. В общую ленту её не добавляем.")
            return
        }
        val confirm = AlertDialog.Builder(this)
            .setTitle("Добавить в общую ленту?")
            .setMessage("Текст или изображение получат устройства этой группы.")
            .setNegativeButton("Отмена") { _, _ -> if (pendingShare === incoming) pendingShare = null }
            .setPositiveButton("Добавить") { _, _ ->
                if (pendingShare === incoming) {
                    pendingShare = null
                    importShare(incoming)
                }
            }.create()
        confirm.setOnCancelListener { if (pendingShare === incoming) pendingShare = null }
        shareDialog = confirm
        show(confirm)
    }

    @Suppress("DEPRECATION")
    private fun importShare(incoming: Intent) {
        try {
            val clip = incoming.clipData
            if (sensitive(clip?.description)) {
                present("Приватная запись. В общую ленту её не добавляем.")
                return
            }
            val mime = incoming.type ?: ""
            when {
                mime.startsWith("image/") -> {
                    val shared: Uri? = if (Build.VERSION.SDK_INT >= 33)
                        incoming.getParcelableExtra(Intent.EXTRA_STREAM, Uri::class.java)
                    else incoming.getParcelableExtra(Intent.EXTRA_STREAM)
                    val uri = shared ?: clip?.takeIf { it.itemCount == 1 }?.getItemAt(0)?.uri
                    if (uri == null) present("Не удалось открыть картинку из «Поделиться».") else publish(null, uri)
                }
                mime == "text/plain" -> {
                    val text = incoming.getCharSequenceExtra(Intent.EXTRA_TEXT)
                        ?: clip?.takeIf { it.itemCount == 1 }?.getItemAt(0)?.text
                    publish(text, null)
                }
                else -> present("Поддерживаются только текст и изображения.")
            }
        } catch (_: RuntimeException) {
            present("Не удалось принять запись. Выбери текст или изображение.")
        }
    }

    private fun publish(source: CharSequence?, image: Uri?) {
        val group = pair ?: return
        if (!active() || paused || busy) return
        if (image != null && (image.scheme != "content" || image.authority.isNullOrEmpty() ||
                image.authority == ClipProvider.authority(this) || image.authority == "io.buferturn.app.clip")) {
            present("Нужна картинка из приложения, которое выдаёт доступ на чтение.")
            return
        }
        if (image == null && (source.isNullOrEmpty() || source.length > MAX)) {
            present("Нужен непустой текст или изображение до 5 МиБ.")
            return
        }
        val text = source?.toString()
        if (text != null && hasCode(text)) {
            present("Код подключения можно вставить только в настройках.")
            return
        }
        val request = generation
        event = ""
        runJob(group, "Не удалось подтвердить отправку. Проверь ленту перед повтором.", {
            val payload = if (image != null) {
                try { Images.load(contentResolver, image) }
                catch (_: Exception) { throw UnreadableImage() }
            } else Payload.text(text)
            if (!resumed || request != generation) throw UserLeft()
            Relay(group).send(payload)
        }, onFailure = { schedulePoll(immediate = true) }) {
            notice("Добавлено в общую ленту")
            schedulePoll(immediate = true)
        }
    }

    private fun openRow(item: Item, preview: FeedPreview?) {
        val group = pair ?: return
        if (!active() || busy || paused || item.createdAt <= now() - TTL) return
        if (preview?.kind == TEXT) {
            chooseLink(preview.links, group)
            return
        }
        val request = generation
        runJob(group, "Не удалось открыть запись.", {
            val payload = loadPayload(item, group)
            if (payload.kind == PNG) FeedPreview("Изображение", Images.decode(payload.bytes, true, 768), PNG)
            else textTile(payload)
        }) { tile ->
            if (!active() || pair !== group || request != generation || item.createdAt <= now() - TTL) return@runJob
            if (tile.kind == TEXT) {
                chooseLink(tile.links, group)
                return@runJob
            }
            val bitmap = tile.bitmap ?: return@runJob
            val image = android.widget.ImageView(this).apply {
                setImageBitmap(bitmap)
                scaleType = android.widget.ImageView.ScaleType.FIT_CENTER
                contentDescription = "Предпросмотр PNG"
                minimumHeight = dp(220)
                setPadding(dp(12), dp(12), dp(12), dp(12))
            }
            show(AlertDialog.Builder(this).setView(image).setNegativeButton("Закрыть", null).create())
        }
    }

    private fun rowActions(item: Item) {
        val group = pair ?: return
        if (!active() || paused || busy) return
        val tile = previews[item.id]?.second
        if (tile == null) {
            event = ""
            runJob(group, "Не удалось открыть запись.", {
                val payload = loadPayload(item, group)
                if (payload.kind == TEXT) textTile(payload) else FeedPreview("Изображение", kind = PNG)
            }) { decoded ->
                if (active() && pair === group) showActions(item, decoded.kind, decoded.caption, decoded.bitmap, true, decoded.links)
            }
        } else showActions(item, tile.kind, tile.caption, tile.bitmap, true, tile.links)
    }

    private fun textTile(payload: Payload): FeedPreview {
        val text = payload.bytes.toString(Charsets.UTF_8)
        return FeedPreview(textPreview(text), kind = TEXT, links = WebLinks.extract(text))
    }

    private fun openLink(value: String, origin: RelayPair?) {
        if (!active() || paused || pair !== origin) return
        val opened = WebLinks.activate(value) { validated ->
            val target = Uri.parse(validated)
            check(target.isHierarchical && (target.scheme == "https" || target.scheme == "http") &&
                !target.host.isNullOrEmpty() && target.userInfo == null)
            startActivity(Intent(Intent.ACTION_VIEW, target).addCategory(Intent.CATEGORY_BROWSABLE))
        }
        if (!opened) present("Не удалось открыть ссылку. Проверьте браузер по умолчанию.")
    }

    private fun chooseLink(links: List<String>, origin: RelayPair?) {
        if (!active() || paused || pair !== origin) return
        WebLinks.route(links, { openLink(it, origin) }) { showLinkOptions(it, origin) }
    }

    private fun showLinkOptions(links: List<String>, origin: RelayPair?) {
        val labels = links.mapIndexed { index, value ->
            val display = if (value.length <= 104) value else value.take(72) + "…" + value.takeLast(28)
            "${index + 1}. $display"
        }.toTypedArray()
        show(AlertDialog.Builder(this).setTitle("Открыть ссылку")
            .setItems(labels) { _, index -> links.getOrNull(index)?.let { openLink(it, origin) } }
            .setNegativeButton("Отмена", null).create())
    }

    private fun showActions(
        item: Item, kind: Int, caption: String, thumbnail: android.graphics.Bitmap?, shared: Boolean,
        links: List<String> = emptyList(),
    ) {
        val choices = if (kind == PNG) arrayOf("Скопировать", "Сохранить PNG") else arrayOf("Скопировать")
        val box = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(18), dp(12), dp(18), dp(6))
        }
        if (thumbnail != null) {
            box.add(android.widget.ImageView(this).apply {
                setImageBitmap(thumbnail)
                scaleType = android.widget.ImageView.ScaleType.FIT_CENTER
                contentDescription = "Предпросмотр PNG"
            }, height = dp(136))
        }
        choices.forEachIndexed { index, label ->
            box.add(button(label, index == 0) {
                dialog?.dismiss()
                if (index == 0) copyItem(item, shared) else savePng(item, shared)
            }, 6)
        }
        if (kind == TEXT && links.isNotEmpty()) {
            val origin = pair
            box.add(button("Открыть ссылку") {
                dialog?.dismiss()
                chooseLink(links, origin)
            }, 6)
        }
        show(AlertDialog.Builder(this).setTitle(caption)
            .setView(box).setNegativeButton("Закрыть", null).create())
    }

    private fun loadPayload(item: Item, group: RelayPair?): Payload {
        if (item.createdAt <= now() - TTL) throw IOException("Expired")
        if (group == null) return (vault ?: throw IOException()).get(item, now())
        val cache = cacheFor(group)
        cache?.read(item, now())?.let { return it }
        val payload = Relay(group).fetch(item)
        if (cache != null && currentCache === cache) runCatching { cache.put(item, payload, null) }
        return payload
    }

    private fun copyItem(item: Item, shared: Boolean) {
        val group = if (shared) pair ?: return else null
        if (!active() || busy || (shared && paused)) return
        val request = generation
        event = ""
        runJob(group, "Не удалось открыть запись. Она могла истечь или быть удалена.", {
            val payload = loadPayload(item, group)
            val direct = payload.kind == TEXT && payload.bytes.size <= DIRECT_TEXT_LIMIT
            if (direct) ClipData.newPlainText("BuferTURN", payload.bytes.toString(Charsets.UTF_8))
            else {
                val export = Device.clipboardVault(this).add(payload, now())
                ClipData.newUri(contentResolver, "BuferTURN", ClipProvider.transferUri(this, export))
            }
        }) { clip ->
            if (!active() || request != generation || (shared && pair !== group) || item.createdAt <= now() - TTL) return@runJob
            val write = {
                if (active() && hasWindowFocus() && request == generation) {
                    try {
                        clip.description.extras = PersistableBundle().apply { putBoolean(SENSITIVE, true) }
                        getSystemService(ClipboardManager::class.java).setPrimaryClip(clip)
                        notice("Скопировано")
                    } catch (_: RuntimeException) { present("Не удалось изменить буфер.") }
                }
            }
            if (hasWindowFocus()) write() else {
                pendingCopy = write
                ui.postDelayed({ if (pendingCopy === write) pendingCopy = null }, 1200)
            }
        }
    }

    @Suppress("DEPRECATION")
    private fun savePng(item: Item, shared: Boolean) {
        val group = if (shared) pair ?: return else null
        if (!active() || paused && shared || saving != null || busy) return
        val request = generation
        event = ""
        runJob(group, "Не удалось подготовить PNG.", { loadPayload(item, group) }) { payload ->
            if (!active() || request != generation || shared && pair !== group || payload.kind != PNG) return@runJob
            val filename = "BuferTURN-" + item.id.take(8) + ".png"
            saving = Document(payload, item, group)
            try {
                startActivityForResult(Intent(Intent.ACTION_CREATE_DOCUMENT).apply {
                    addCategory(Intent.CATEGORY_OPENABLE)
                    type = "image/png"
                    putExtra(Intent.EXTRA_TITLE, filename)
                }, SAVE_PNG)
            } catch (_: RuntimeException) {
                saving = null
                present("Android не нашёл приложение для сохранения файла.")
            }
        }
    }

    @Suppress("DEPRECATION")
    override fun onActivityResult(requestCode: Int, resultCode: Int, data: Intent?) {
        super.onActivityResult(requestCode, resultCode, data)
        if (requestCode == INSTALL_RESULT) { updater.onInstallerResult(resultCode); return }
        if (requestCode != SAVE_PNG) return
        val source = saving
        saving = null
        val target = data?.data
        if (resultCode != RESULT_OK || target?.scheme != "content") return
        if (source == null || source.item.createdAt <= now() - TTL ||
            source.group != null && pair?.token != source.group.token) {
            present("Запись недоступна. Открой её и выбери «Сохранить PNG» ещё раз.")
            return
        }
        event = ""
        runJob(null, "PNG не сохранился. Проверь место и права на выбранный файл.", {
            val out = contentResolver.openOutputStream(target, "wt") ?: throw IOException()
            out.use { it.write(source.payload.bytes) }
        }) { notice("PNG сохранён") }
    }

    private fun resumePairing() {
        val draft = pairingDraft ?: return
        if (!active() || loading || busy || pendingShare != null || dialog?.isShowing == true) return
        pairingDraft = null
        if (!paused && !storageError && draft.device == pair?.digest) showSettings(draft)
    }

    private fun showSettings(restored: PairingDraft? = null) {
        if (!active() || busy || loading) return
        val store = vault ?: return
        val group = pair
        val draft = (restored ?: pairingDraft)?.takeIf { it.device == group?.digest }
        pairingDraft = null
        var fields: kotlin.Pair<EditText, EditText>? = null
        val box = settingsBox()
        if (group != null) {
            box.add(label("Подключено к группе", 16, INK, true))
            box.add(label(group.base, 14), 3)
            box.add(label("ID устройства: " + group.digest.take(12), 13, MUTED), 3)
            box.add(label("Для отзыва устройства передай ID администратору. Для новой группы нужен новый код.", 13, MUTED), 4)
            box.add(button("Забыть подключение") {
                if (busy) return@button
                confirm("Забыть подключение?", "Кэш этой группы будет удалён. Лента на сервере и прежняя локальная история сохранятся.", "Забыть") {
                    event = ""
                    runJob(null, "Не удалось забыть подключение.", { store.disconnect(); openCache(store, null) }) { changeGroup(null) }
                }
            }, 8)
        }
        box.add(button(if (paused) "Возобновить обмен" else "Приостановить обмен") {
            if (busy) return@button
            val next = !paused
            dialog?.dismiss()
            val old = pair
            event = ""
            runJob(null, "Не удалось изменить паузу.", { store.setPaused(next) }) {
                paused = next
                changeGroup(if (next) old else null)
                if (!next) loadVault()
            }
        }, 12)
        if (!paused) {
            val address = field(box, "HTTPS-адрес сервера", "https://…", secret = false)
            val code = field(box, "Одноразовый код", "ct2.…", secret = true)
            fields = address to code
            if (draft != null) {
                address.setText(draft.address)
                code.setText(draft.code)
            } else if (group != null) address.setText(group.base)
            val action = if (group == null) "Подключить устройство" else "Перепривязать устройство"
            val proceed = {
                if (group == null) connect(address, code)
                else {
                    val url = address.text.toString()
                    val secret = code.text.toString()
                    confirm("Заменить подключение?", "Кэш прежней группы будет удалён. Прежняя локальная история сохранится.",
                        "Перепривязать") { enroll(url, secret) }
                }
            }
            box.add(button(action, true, proceed), 8)
            address.setOnEditorActionListener { _, which, _ ->
                if (which == EditorInfo.IME_ACTION_NEXT) { code.requestFocus(); true } else false
            }
            code.setOnEditorActionListener { _, which, _ ->
                if (which == EditorInfo.IME_ACTION_DONE) { proceed(); true } else false
            }
        }
        box.add(label(updater.installedLabel, 13, MUTED), 8)
        if (updater.enabled) box.add(button("Проверить обновления") { updater.panel() }, 8)
        else box.add(label("Обновления в этой сборке отключены", 13, MUTED), 4)
        box.add(label("Лента: до 50 записей за 7 дней. До 5 МиБ на запись, до 25 МиБ суммарно.", 13, MUTED), 12)
        box.add(button("Очистить кэш") {
            confirm("Очистить кэш?", "Удалить сохранённые копии общей ленты с телефона? Сервер и прежняя история не изменятся. Кэш снова заполнится при следующей синхронизации.", "Очистить") {
                val group = pair
                runJob(null, "Не удалось очистить кэш.", {
                    currentCache = null
                    val disk = store.feedCache()
                    disk.pruneCache(emptySet())
                    if (group != null) currentCache = FeedCache(disk, group)
                }) {
                    if (group === pair) {
                        changeGroup(group)
                    }
                    notice("Кэш очищен")
                }
            }
        }, 8)
        box.add(button("Прежние локальные записи") { showLocalHistory(store) }, 8)
        box.add(button("Очистить локальную историю") {
            confirm("Очистить локальную историю?", "Общая лента на сервере и системный буфер не изменятся.", "Очистить") {
                event = ""
                runJob(null, "Не удалось очистить локальную историю.", { store.clear() }) { notice("Локальная история очищена") }
            }
        }, 8)
        showSheet("Настройки", box, settings = true)
        fields?.let { (address, code) ->
            val owner = dialog ?: return@let
            form = Form(owner, address, code)
            if (draft != null) {
                val focused = if (draft.codeFocused) code else address
                focused.requestFocus()
                focused.setSelection(focused.length())
            }
        }
    }

    private fun connect(address: EditText, code: EditText) {
        run {
            try { RelayPair.normalizeAddress(address.text.toString().trim()) }
            catch (_: IllegalArgumentException) {
                address.error = "Нужен HTTPS-адрес без логина, параметров и #."
                address.requestFocus()
                return
            }
        }
        val url = address.text.toString()
        val secret = code.text.toString()
        try { Enrollment.begin(url.trim(), secret.trim()) }
        catch (_: Exception) {
            code.error = "Нужен одноразовый код ct2. из 91 символа."
            code.requestFocus()
            return
        }
        enroll(url, secret)
    }

    private fun enroll(address: String, code: String) {
        if (busy || paused) return
        val store = vault ?: return
        val url = address.trim()
        val next = try { Enrollment.begin(url, code.trim()) }
        catch (_: Exception) {
            dialog?.dismiss()
            present("Проверь HTTPS-адрес и одноразовый код ct2.")
            return
        }
        dialog?.dismiss()
        event = ""
        runJob(null, "Не удалось подключиться. Проверь адрес и связь. Тот же код можно повторить вручную.", {
            val staged = store.stage(next)
            try {
                Relay(staged.device).activate(staged)
                val result = snapshot(staged.device)
                store.pair(url, staged.deviceCode)
                openCache(store, null)
                openCache(store, staged.device)
                result
            } catch (problem: Relay.Status) {
                if (problem.code != 401 && problem.code != 403) throw problem
                store.endStage()
                throw InviteRejected()
            }
        }) { result ->
            changeGroup(result.credential)
            if (active()) applySnapshot(result)
            notice("Устройство подключено")
        }
    }

    private fun settingsBox() = LinearLayout(this).apply {
        orientation = LinearLayout.VERTICAL
        setPadding(dp(18), dp(8), dp(18), dp(16))
        importantForAutofill = View.IMPORTANT_FOR_AUTOFILL_NO_EXCLUDE_DESCENDANTS
        if (Build.VERSION.SDK_INT >= 29) importantForContentCapture = View.IMPORTANT_FOR_CONTENT_CAPTURE_NO_EXCLUDE_DESCENDANTS
    }

    private fun field(box: LinearLayout, caption: String, hintText: String, secret: Boolean): EditText {
        val edit = EditText(this).apply {
            id = View.generateViewId()
            hint = hintText
            setHintTextColor(MUTED)
            setTextColor(INK)
            setSingleLine()
            isSaveEnabled = false
            importantForAutofill = View.IMPORTANT_FOR_AUTOFILL_NO
            inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_FLAG_NO_SUGGESTIONS or
                (if (secret) InputType.TYPE_TEXT_VARIATION_PASSWORD else InputType.TYPE_TEXT_VARIATION_URI)
            imeOptions = EditorInfo.IME_FLAG_NO_PERSONALIZED_LEARNING or
                (if (secret) EditorInfo.IME_ACTION_DONE else EditorInfo.IME_ACTION_NEXT)
            filters = arrayOf(InputFilter.LengthFilter(if (secret) 128 else 1025))
            minHeight = dp(48)
        }
        box.add(label(caption, 13, MUTED).apply { labelFor = edit.id }, 9)
        box.add(edit)
        return edit
    }

    private fun showLocalHistory(store: Vault) {
        dialog?.dismiss()
        event = ""
        runJob(null, "Не удалось открыть прежние записи.", { store.list(now()) }) { local ->
            if (!active()) return@runJob
            val box = settingsBox()
            box.add(label("Старые локальные записи не отправляются в общую ленту.", 13, MUTED))
            if (local.isEmpty()) box.add(label("Локальных записей нет."), 4)
            local.forEachIndexed { index, item ->
                box.add(button(if (item.kind == PNG) "Изображение · " + (index + 1) else "Текст · " + (index + 1)) {
                    dialog?.dismiss()
                    runJob(null, "Не удалось открыть запись.", { loadPayload(item, null) }) { payload ->
                        if (!active()) return@runJob
                        val preview = if (payload.kind == TEXT) textPreview(payload.bytes.toString(Charsets.UTF_8)) else "Изображение"
                        showActions(item, payload.kind, preview, null, false)
                    }
                }, 7)
            }
            showSheet("Прежние локальные записи", box, settings = true)
        }
    }

    private fun confirm(title: String, message: String, action: String, yes: () -> Unit) {
        if (busy || !active()) return
        show(AlertDialog.Builder(this).setTitle(title).setMessage(message)
            .setNegativeButton("Отмена", null).setPositiveButton(action) { _, _ -> yes() }.create(), settings = true)
    }

    private fun showSheet(title: String, box: View, settings: Boolean) {
        val scroll = ScrollView(this).apply { addView(box) }
        show(AlertDialog.Builder(this).setTitle(title).setView(scroll).setNegativeButton("Закрыть", null).create(), settings)
    }

    private fun show(next: AlertDialog, settings: Boolean = false) {
        if (!active()) return
        dialog?.dismiss()
        dialog = next
        inSettings = settings
        if (settings) ui.removeCallbacks(pulse)
        if (settings) next.window?.addFlags(WindowManager.LayoutParams.FLAG_SECURE)
        next.setOnDismissListener {
            if (dialog === next) {
                dialog = null
                inSettings = false
                if (settings) {
                    settingsControl.requestFocus()
                    schedulePoll(immediate = !polled || android.os.SystemClock.elapsedRealtime() - lastPoll >= FOREGROUND_POLL_MS)
                }
            }
            if (form?.owner === next) form = null
            if (shareDialog === next) shareDialog = null
        }
        next.setCanceledOnTouchOutside(true)
        next.show()
        next.window?.setBackgroundDrawable(shape(CARD, 16))
        @Suppress("DEPRECATION")
        next.window?.setSoftInputMode(WindowManager.LayoutParams.SOFT_INPUT_ADJUST_RESIZE)
    }
}
