package io.buferturn.app

import android.content.Context
import android.content.res.ColorStateList
import android.graphics.Color
import android.graphics.Typeface
import android.graphics.drawable.GradientDrawable
import android.graphics.drawable.RippleDrawable
import android.text.SpannableString
import android.text.Spanned
import android.text.TextUtils
import android.text.style.ForegroundColorSpan
import android.util.TypedValue
import android.view.Gravity
import android.view.View
import android.view.ViewGroup
import android.widget.BaseAdapter
import android.widget.Button
import android.widget.ImageView
import android.widget.LinearLayout
import android.widget.TextView
import io.buferturn.app.Wire.Item
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale
import java.util.UUID
import kotlin.math.roundToInt

internal const val PAPER = 0xff101010.toInt()
internal const val INK = 0xffe8e4d9.toInt()
internal const val MUTED = 0xffaaa79f.toInt()
internal const val ACTION = 0xfff0443e.toInt()
internal const val CORAL = 0xffff655f.toInt()
internal const val CARD = 0xff181818.toInt()
internal const val EDGE = 0xff353535.toInt()
internal const val ERROR_BG = 0xff38231d.toInt()
internal const val FILL = ViewGroup.LayoutParams.MATCH_PARENT
internal const val WRAP = ViewGroup.LayoutParams.WRAP_CONTENT

internal fun Context.dp(value: Int): Int = (value * resources.displayMetrics.density).roundToInt()

internal fun Context.shape(color: Int, radius: Int, edge: Int? = null) =
    GradientDrawable().apply {
        setColor(color)
        cornerRadius = dp(radius).toFloat()
        if (edge != null) setStroke(dp(1), edge)
    }

internal fun Context.ripple(color: Int, radius: Int = 12, edge: Int? = null) =
    RippleDrawable(ColorStateList.valueOf(0x33ffffff), shape(color, radius, edge), shape(Color.WHITE, radius))

private val typefaces = HashMap<String, Typeface>()

internal fun Context.inter(weight: String): Typeface = typefaces.getOrPut(weight) {
    val id = resources.getIdentifier(weight, "font", packageName)
    if (id != 0) resources.getFont(id) else Typeface.DEFAULT
}

internal fun Context.label(value: CharSequence, size: Int = 14, color: Int = INK, bold: Boolean = false) =
    TextView(this).apply {
        text = value
        setTextSize(size.toFloat())
        setTextColor(color)
        typeface = inter(if (bold) "inter_semibold" else "inter_regular")
    }

// Match the native desktop wordmark: the accent is a baseline glyph, not a link underline.
internal fun Context.brandHeader(): LinearLayout {
    val title = "BuferTURN"
    val spoken = if (packageName.endsWith(".qa")) "$title · QA" else title
    val mark = SpannableString(title + "_" + spoken.removePrefix(title)).apply {
        setSpan(ForegroundColorSpan(ACTION), title.length, title.length + 1, Spanned.SPAN_EXCLUSIVE_EXCLUSIVE)
    }
    return LinearLayout(this).also { block ->
        block.orientation = LinearLayout.VERTICAL
        block.add(label("[ БУФЕР ОБМЕНА / ANDROID ]", 10, CORAL).apply {
            typeface = inter("jetbrains_mono_medium")
            includeFontPadding = false
            letterSpacing = .06f
            importantForAccessibility = View.IMPORTANT_FOR_ACCESSIBILITY_NO
            setSingleLine()
            ellipsize = TextUtils.TruncateAt.END
        })
        block.add(label(mark, 31).apply {
            typeface = inter("inter_display_black")
            includeFontPadding = false
            contentDescription = spoken
            if (android.os.Build.VERSION.SDK_INT >= 28) isAccessibilityHeading = true
            setSingleLine()
            letterSpacing = -.005f
            setAutoSizeTextTypeUniformWithConfiguration(16, 31, 1, TypedValue.COMPLEX_UNIT_SP)
            ellipsize = TextUtils.TruncateAt.END
        }, 3)
    }
}

internal fun Context.button(value: String, prominent: Boolean = false, click: () -> Unit) =
    Button(this).apply {
        text = value
        isAllCaps = false
        setTextSize(15f)
        typeface = inter("inter_bold")
        setTextColor(if (prominent) PAPER else INK)
        minHeight = dp(48)
        minimumHeight = minHeight
        minWidth = 0
        minimumWidth = 0
        setPadding(dp(12), 0, dp(12), 0)
        backgroundTintList = null
        background = ripple(if (prominent) ACTION else CARD, 9, if (prominent) null else EDGE)
        setOnClickListener { click() }
    }

internal fun LinearLayout.add(view: View, top: Int = 0, width: Int = FILL, height: Int = WRAP) {
    addView(view, LinearLayout.LayoutParams(width, height).apply { topMargin = context.dp(top) })
}

internal class FeedAdapter(
    private val context: Context,
    private val preview: (Item) -> FeedPreview?,
    private val open: (Item, FeedPreview?) -> Unit,
    private val actions: (Item) -> Unit,
    private val copy: (Item) -> Unit,
) : BaseAdapter() {
    private var entries = emptyList<Item>()
    private val stamp = SimpleDateFormat("dd.MM · HH:mm", Locale.ROOT)

    private val additions = mutableSetOf<String>()
    private var animateUntil = 0L

    fun animateAdditions(ids: List<String>) {
        additions.clear()
        additions.addAll(ids)
        animateUntil = android.os.SystemClock.uptimeMillis() + 1500
    }

    fun setItems(items: List<Item>) {
        if (sameFeed(entries, items)) return
        entries = items
        notifyDataSetChanged()
    }

    fun entryAt(index: Int) = entries.getOrNull(index)
    fun indexOf(id: String?) = entries.indexOfFirst { it.id == id }
    override fun getCount() = entries.size
    override fun getItem(position: Int) = entries[position]
    override fun getItemId(position: Int) = UUID.fromString(entries[position].id).mostSignificantBits
    override fun hasStableIds() = true
    override fun areAllItemsEnabled() = false
    override fun isEnabled(position: Int) = false // inner buttons handle input and accessibility

    override fun getView(position: Int, convertView: View?, parent: ViewGroup): View =
        (convertView as? FeedRow ?: FeedRow(context)).also { bind(it, getItem(position)) }

    fun bind(row: FeedRow, item: Item) {
        if (row.tag != item.id) {
            row.animate().cancel()
            row.alpha = 1f
        }
        row.tag = item.id
        val tile = preview(item)
        if (tile != null && additions.remove(item.id) && android.os.SystemClock.uptimeMillis() < animateUntil) {
            row.alpha = 0.6f
            row.animate().alpha(1f).setDuration(150).start()
        }
        row.caption.text = tile?.caption ?: "Запись"
        row.meta.text = stamp.format(Date(item.createdAt))
        row.thumb.setImageBitmap(tile?.bitmap)
        row.thumb.visibility = if (tile?.bitmap == null) View.GONE else View.VISIBLE
        row.body.contentDescription = row.caption.text
        row.body.isLongClickable = true
        row.menu.contentDescription = "Действия: " + row.caption.text
        row.body.setOnClickListener { open(item, tile) }
        row.body.setOnLongClickListener { copy(item); true }
        row.menu.setOnClickListener { actions(item) }
    }
}

internal class FeedRow(context: Context) : LinearLayout(context) {
    val body = LinearLayout(context)
    val thumb = ImageView(context)
    val caption = context.label("", 15, INK, true)
    val meta = context.label("", 12, MUTED)
    val menu = context.button("⋮") {}

    init {
        orientation = HORIZONTAL
        gravity = Gravity.CENTER_VERTICAL
        val d = context::dp
        minimumHeight = d(58)
        setPadding(d(4), 0, d(4), 0)
        background = context.shape(CARD, 8)
        body.apply {
            orientation = HORIZONTAL
            minimumHeight = d(56)
            gravity = Gravity.CENTER_VERTICAL
            isFocusable = true
            isClickable = true
            background = context.ripple(Color.TRANSPARENT)
            setPadding(d(10), d(6), d(6), d(6))
        }
        thumb.apply {
            scaleType = ImageView.ScaleType.FIT_CENTER
            background = context.shape(PAPER, 7, EDGE)
            importantForAccessibility = View.IMPORTANT_FOR_ACCESSIBILITY_NO
            visibility = View.GONE
        }
        body.addView(thumb, LayoutParams(d(40), d(40)).apply { marginEnd = d(10) })
        val words = LinearLayout(context).apply { orientation = VERTICAL }
        caption.maxLines = 1
        caption.ellipsize = TextUtils.TruncateAt.END
        caption.importantForAccessibility = View.IMPORTANT_FOR_ACCESSIBILITY_NO
        meta.importantForAccessibility = View.IMPORTANT_FOR_ACCESSIBILITY_NO
        words.add(caption)
        words.add(meta)
        body.addView(words, LayoutParams(0, WRAP, 1f))
        addView(body, LayoutParams(0, WRAP, 1f))
        menu.setTextSize(20f)
        menu.background = context.ripple(Color.TRANSPARENT)
        addView(menu, LayoutParams(d(48), d(48)))
    }
}
