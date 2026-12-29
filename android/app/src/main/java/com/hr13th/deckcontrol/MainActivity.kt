package com.hr13th.deckcontrol

import android.content.Context
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.graphics.ImageDecoder
import android.graphics.drawable.AnimatedImageDrawable
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.os.VibrationEffect
import android.os.Vibrator
import android.util.Base64
import androidx.activity.ComponentActivity
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.compose.setContent
import androidx.activity.result.PickVisualMediaRequest
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.animation.animateColorAsState
import androidx.compose.animation.core.animateFloatAsState
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.gestures.detectTapGestures
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.aspectRatio
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.sizeIn
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.draw.shadow
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.sp
import androidx.compose.ui.viewinterop.AndroidView
import android.widget.ImageView
import java.nio.ByteBuffer
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import java.io.File

class MainActivity : ComponentActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setContent { DeckApp() }
    }
}

private val BG = Color(0xFF0b0e14)
private val MUTED = Color(0xFF8b98a9)
private val PAGE_FG = Color(0xFFc9d1d9)
private val PAGE_DIM = Color(0xFF39465a)
private val BG_FILE = "app_background"

@Composable
fun DeckApp() {
    val context = LocalContext.current
    val prefs = remember { context.getSharedPreferences("deck", Context.MODE_PRIVATE) }
    var host by remember { mutableStateOf(prefs.getString("host", "") ?: "") }
    var portText by remember { mutableStateOf(prefs.getString("port", "8686") ?: "8686") }
    var token by remember { mutableStateOf(prefs.getString("token", "") ?: "") }
    var pages by remember { mutableStateOf<List<Page>>(emptyList()) }
    var page by remember { mutableStateOf(0) }
    var connected by remember { mutableStateOf(false) }
    var showSettings by remember { mutableStateOf(pages.isEmpty()) }
    var bgBitmap by remember { mutableStateOf(loadBackground(context)) }
    val wsHolder = remember { arrayOfNulls<WsClient>(1) }

    val pickBackground = rememberLauncherForActivityResult(
        ActivityResultContracts.PickVisualMedia()
    ) { uri: Uri? ->
        if (uri != null && saveBackgroundImage(context, uri)) {
            bgBitmap = loadBackground(context)
        }
    }

    DisposableEffect(host, portText, token) {
        val client = WsClient(
            context = context,
            host = host,
            port = portText.toIntOrNull() ?: 8686,
            token = token,
            onLayout = { json ->
                val parsed = DeckModel.parseLayout(json)
                pages = parsed
                if (page >= parsed.size) page = 0
            },
            onStatus = { connected = it },
            onPage = { idx ->
                // PC-driven page change (deck next/prev button); clamp so a
                // stale index can never go out of range.
                if (pages.isNotEmpty()) page = idx.coerceIn(0, pages.lastIndex)
            },
        )
        wsHolder[0] = client
        try {
            client.connect()
        } catch (_: Exception) {
            // Never let a dial attempt take the app down; WsClient retries
            // on its own.
        }
        onDispose {
            client.close()
            wsHolder[0] = null
        }
    }

    BoxWithConstraints(Modifier.fillMaxSize()) {
        // Mini keycap for the page nav: a quarter of a main key's width,
        // with an invisible touch margin so large fingers land it easily.
        val navBtn = (((maxWidth - 16.dp) / 8f) / 4f).coerceIn(24.dp, 64.dp)
        val bg = bgBitmap
        if (bg != null) {
            Image(bitmap = bg.asImageBitmap(), contentDescription = null,
                  contentScale = ContentScale.Crop, modifier = Modifier.fillMaxSize())
            // Scrim so the deck stays readable over any photo.
            Box(Modifier.fillMaxSize().background(Color(0xAA0b0e14)))
        }

        Column(Modifier.fillMaxSize()
            .background(if (bg != null) Color.Transparent else BG)) {
            Row(
                Modifier.fillMaxWidth().padding(horizontal = 12.dp, vertical = 10.dp),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                // connection status (left)
                Row(Modifier.weight(1f), verticalAlignment = Alignment.CenterVertically) {
                    Box(
                        Modifier.size(10.dp).clip(CircleShape)
                            .background(if (connected) Color(0xFF2ea043) else Color(0xFFd29922))
                    )
                    Spacer(Modifier.width(8.dp))
                    Text(
                        if (connected) "connected" else "disconnected",
                        color = MUTED, fontSize = 12.sp,
                    )
                }
                // page name between two mini keycap buttons (centre)
                if (pages.isNotEmpty()) {
                    @Composable
                    fun NavButton(glyph: String, enabled: Boolean,
                                  onClick: () -> Unit) {
                        val shape = RoundedCornerShape(12.dp)
                        Box(
                            Modifier
                                // clickable first so the invisible margin
                                // counts towards the touch target
                                .clickable(enabled = enabled, onClick = onClick)
                                .padding(6.dp)
                                .size(navBtn)
                                .clip(shape)
                                .background(Brush.linearGradient(
                                    listOf(Color(0xFF2a3444),
                                           Color(0xFF161d28))))
                                .border(1.5.dp,
                                        if (enabled) Color(0xFF3d4a5c)
                                        else Color(0xFF232c3a), shape),
                            contentAlignment = Alignment.Center,
                        ) {
                            Text(glyph,
                                 fontSize = with(LocalDensity.current) {
                                     (navBtn * 0.45f).toSp()
                                 },
                                 color = if (enabled) PAGE_FG else PAGE_DIM)
                        }
                    }

                    Row(verticalAlignment = Alignment.CenterVertically) {
                        NavButton("‹", page > 0) {
                            page = (page - 1).coerceAtLeast(0)
                        }
                        Text(
                            pages.getOrNull(page)?.name ?: "",
                            color = PAGE_FG, fontSize = 18.sp,
                            textAlign = TextAlign.Center,
                        )
                        NavButton("›", page < pages.lastIndex) {
                            page = (page + 1).coerceAtMost(pages.lastIndex)
                        }
                    }
                }
                // settings — plain text, right
                Row(
                    Modifier.weight(1f),
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.End,
                ) {
                    TextButton(onClick = { showSettings = true }) {
                        Text("Settings", color = MUTED, fontSize = 13.sp)
                    }
                }
            }

            if (pages.isEmpty()) {
                Box(Modifier.weight(1f).fillMaxWidth(), contentAlignment = Alignment.Center) {
                    Text(
                        "Open Settings, enter the PC's address and pairing token,\nthen tap a key once connected.",
                        color = MUTED, textAlign = TextAlign.Center,
                    )
                }
            } else {
                val current = pages[page]
                // Square keys sized to fit: identical for occupied and empty
                // buttons, centred in the remaining space.
                BoxWithConstraints(
                    Modifier.weight(1f).fillMaxWidth().padding(8.dp),
                    contentAlignment = Alignment.Center,
                ) {
                    val btn = minOf(maxWidth / 8f, maxHeight / 4f)
                    Column(horizontalAlignment = Alignment.CenterHorizontally) {
                        for (r in 0..3) {
                            Row {
                                for (c in 0..7) {
                                    val idx = r * 8 + c
                                    KeyButton(
                                        key = current.keys.getOrNull(idx),
                                        modifier = Modifier.size(btn),
                                        btnSize = btn,
                                        onClick = {
                                            wsHolder[0]?.sendPress(page, idx)
                                            vibrate(context)
                                        },
                                    )
                                }
                            }
                        }
                    }
                }
            }
        }
    }

    if (showSettings) {
        SettingsDialog(
            initialHost = host, initialPort = portText, initialToken = token,
            hasBackground = bgBitmap != null,
            onPickBackground = {
                pickBackground.launch(PickVisualMediaRequest())
            },
            onRemoveBackground = {
                File(context.filesDir, BG_FILE).delete()
                bgBitmap = null
            },
            onDismiss = { showSettings = false },
            onSave = { nh, np, nt ->
                prefs.edit().putString("host", nh).putString("port", np)
                    .putString("token", nt).apply()
                host = nh; portText = np; token = nt
                showSettings = false
            },
        )
    }
}

/// Map a Windows font family name onto the closest Android generic family.
fun fontFamilyFor(name: String): FontFamily = when {
    name.isEmpty() -> FontFamily.Default
    name.contains("mono", ignoreCase = true) -> FontFamily.Monospace
    name.contains("serif", ignoreCase = true) &&
        !name.contains("sans", ignoreCase = true) -> FontFamily.Serif
    name.contains("cursive", ignoreCase = true) ||
        name.contains("script", ignoreCase = true) -> FontFamily.Cursive
    else -> FontFamily.SansSerif
}

fun isGifBytes(b: ByteArray): Boolean =
    b.size >= 3 && b[0] == 'G'.code.toByte() &&
        b[1] == 'I'.code.toByte() && b[2] == 'F'.code.toByte()

/// True for animated WebP: RIFF/WEBP container holding an ANIM/ANMF
/// chunk. Content-based (like the PC player) so a mislabeled imageType
/// still animates; a still WebP returns false and keeps the static path.
fun isAnimatedWebpBytes(b: ByteArray): Boolean {
    if (b.size < 16) return false
    fun at(i: Int, c: Char) = b[i] == c.code.toByte()
    if (!at(0, 'R') || !at(1, 'I') || !at(2, 'F') || !at(3, 'F')) return false
    if (!at(8, 'W') || !at(9, 'E') || !at(10, 'B') || !at(11, 'P')) return false
    for (i in 12 until b.size - 3) {
        if (at(i, 'A') && at(i + 1, 'N') && (at(i + 2, 'I') || at(i + 2, 'M'))) {
            return true // ANIM container or ANMF frame chunk
        }
    }
    return false
}

/// Animated icon (GIF or WebP): plays on loop while the key is on screen.
/// ImageDecoder handles GIF/WebP animation from API 28; older devices fall
/// back to the (static) first frame so nothing ever breaks.
@Composable
fun GifIcon(bytes: ByteArray, modifier: Modifier) {
    val anim = remember(bytes) {
        if (Build.VERSION.SDK_INT >= 28) try {
            ImageDecoder.decodeDrawable(
                ImageDecoder.createSource(ByteBuffer.wrap(bytes))
            ) as? AnimatedImageDrawable
        } catch (_: Exception) {
            null
        } else {
            null
        }
    }
    if (anim != null) {
        DisposableEffect(anim) {
            anim.start()
            onDispose { anim.stop() }
        }
        AndroidView(
            factory = { ctx ->
                ImageView(ctx).apply { scaleType = ImageView.ScaleType.FIT_CENTER }
            },
            update = { it.setImageDrawable(anim) },
            modifier = modifier,
        )
    } else {
        val bmp = remember(bytes) {
            try {
                BitmapFactory.decodeByteArray(bytes, 0, bytes.size)
            } catch (_: Exception) {
                null
            }
        }
        if (bmp != null) {
            Image(bitmap = bmp.asImageBitmap(), contentDescription = null,
                  contentScale = ContentScale.Fit, modifier = modifier)
        }
    }
}

@Composable
fun KeyButton(
    key: Key?,
    modifier: Modifier = Modifier,
    btnSize: androidx.compose.ui.unit.Dp = 48.dp,
    onClick: () -> Unit,
) {
    val base = parseColor(key?.bg) ?: Color(0xFF1c2431)
    val fg = parseColor(key?.fg) ?: Color(0xFFe6edf3)
    var pressed by remember { mutableStateOf(false) }

    // Depress + glow feedback: the key sinks (elevation/scale down) while its
    // rim and shadow light up in its own accent colour, then spring back.
    val elev by animateFloatAsState(if (pressed) 2f else 8f, label = "elev")
    val scale by animateFloatAsState(if (pressed) 0.94f else 1f, label = "scale")
    val glowTarget = base.lighten(0.55f)
    val glow by animateColorAsState(
        targetValue = if (pressed) glowTarget else Color.Transparent,
        label = "glow",
    )
    val shape = RoundedCornerShape(16.dp)

    val icon = key?.icon?.trim().orEmpty()
    val label = key?.label?.trim().orEmpty()
    val img = key?.image?.trim().orEmpty()
    val bytes = remember(img) {
        if (img.isEmpty()) null else try {
            Base64.decode(img, Base64.DEFAULT)
        } catch (_: Exception) {
            null
        }
    }
    val isAnim = bytes != null && (key?.imageType == "gif" ||
        isGifBytes(bytes) || isAnimatedWebpBytes(bytes))
    val bitmap = remember(bytes, isAnim) {
        if (bytes == null || isAnim) null else try {
            BitmapFactory.decodeByteArray(bytes, 0, bytes.size)
        } catch (_: Exception) {
            null
        }
    }

    val density = LocalDensity.current
    val iconSp = with(density) { (btnSize * 0.5f).toSp() }
    val labelSp = with(density) { (btnSize * 0.2f).toSp() }

    Box(
        modifier
            .padding(4.dp)
            .graphicsLayer { scaleX = scale; scaleY = scale }
            .shadow(
                elevation = elev.dp,
                shape = shape,
                ambientColor = Color.Black.copy(alpha = 0.4f),
                spotColor = glow,
            )
            .clip(shape)
            .background(
                Brush.linearGradient(
                    listOf(base.lighten(0.25f), base.lighten(0.05f), base.darken(0.25f))
                )
            )
            .border(2.dp, glow, shape)
            .pointerInput(Unit) {
                detectTapGestures(onPress = {
                    pressed = true
                    onClick()                 // fire the press immediately…
                    tryAwaitRelease()         // …but keep the depressed look
                    pressed = false           //    until the finger lifts.
                })
            }
            .padding((btnSize * 0.08f).coerceAtMost(6.dp)),
        contentAlignment = Alignment.Center,
    ) {
        val pos = (key?.textPos ?: "").ifEmpty { "bc" }
        val v = pos[0]
        val hz = if (pos.length > 1) pos[1] else 'c'
        val labelFont = remember(key?.font) { fontFamilyFor(key?.font ?: "") }
        val labelSize = if ((key?.fontSize ?: 0) > 0) (key!!.fontSize).sp
        else labelSp
        val labelAlign = when (hz) {
            'l' -> TextAlign.Left
            'r' -> TextAlign.Right
            else -> TextAlign.Center
        }

        @Composable
        fun LabelText(mod: Modifier) {
            // Multi-line labels show every line they carry; single-line
            // labels keep the old 1/2-line cap.
            val nl = label.count { it == '\n' }
            val maxL = if (nl > 0) (nl + 1).coerceAtMost(5)
                       else if (btnSize < 60.dp) 1 else 2
            Text(label, color = fg, fontSize = labelSize, lineHeight = labelSize,
                 maxLines = maxL,
                 textAlign = labelAlign, fontFamily = labelFont, modifier = mod)
        }

        @Composable
        fun IconBlock() {
            val iconMod = Modifier
                .fillMaxWidth(if (label.isEmpty()) 0.92f else 0.8f)
                .aspectRatio(1f)
            when {
                isAnim && bytes != null -> GifIcon(bytes, iconMod)
                bitmap != null -> Image(bitmap = bitmap.asImageBitmap(),
                                        contentDescription = null,
                                        contentScale = ContentScale.Fit,
                                        modifier = iconMod)
                icon.isNotEmpty() -> Text(icon, fontSize = iconSp, lineHeight = iconSp)
            }
        }

        if (v == 'm') {
            // Middle row: the label overlays the centred icon.
            Box(contentAlignment = when (hz) {
                'l' -> Alignment.CenterStart
                'r' -> Alignment.CenterEnd
                else -> Alignment.Center
            }) {
                IconBlock()
                if (label.isNotEmpty()) LabelText(Modifier.fillMaxWidth())
            }
        } else {
            Column(horizontalAlignment = Alignment.CenterHorizontally) {
                if (v == 't' && label.isNotEmpty()) LabelText(Modifier.fillMaxWidth())
                IconBlock()
                if (v == 'b' && label.isNotEmpty()) LabelText(Modifier.fillMaxWidth())
            }
        }
    }
}

@Composable
fun SettingsDialog(
    initialHost: String, initialPort: String, initialToken: String,
    hasBackground: Boolean,
    onPickBackground: () -> Unit,
    onRemoveBackground: () -> Unit,
    onDismiss: () -> Unit,
    onSave: (String, String, String) -> Unit,
) {
    var h by remember { mutableStateOf(initialHost) }
    var p by remember { mutableStateOf(initialPort) }
    var t by remember { mutableStateOf(initialToken) }
    AlertDialog(
        onDismissRequest = onDismiss,
        confirmButton = {
            TextButton(onClick = { onSave(h.trim(), p.trim(), t.trim()) }) { Text("Save") }
        },
        dismissButton = { TextButton(onClick = onDismiss) { Text("Cancel") } },
        text = {
            Column {
                OutlinedTextField(value = h, onValueChange = { h = it },
                    label = { Text("PC host / IP") }, singleLine = true)
                OutlinedTextField(value = p, onValueChange = { p = it },
                    label = { Text("Port") }, singleLine = true)
                OutlinedTextField(value = t, onValueChange = { t = it },
                    label = { Text("Pairing token") }, singleLine = true)
                Spacer(Modifier.height(14.dp))
                Text("Background", color = MUTED, fontSize = 12.sp)
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    TextButton(onClick = onPickBackground) {
                        Text(if (hasBackground) "Change image…" else "Select image…")
                    }
                    if (hasBackground) {
                        TextButton(onClick = onRemoveBackground) { Text("Use default") }
                    }
                }
            }
        },
    )
}

fun Color.lighten(f: Float): Color =
    Color(red + (1 - red) * f, green + (1 - green) * f, blue + (1 - blue) * f, alpha)

fun Color.darken(f: Float): Color =
    Color(red * (1 - f), green * (1 - f), blue * (1 - f), alpha)

fun parseColor(hex: String?): Color? {
    val h = hex?.trim()?.removePrefix("#") ?: return null
    if (h.length != 6) return null
    return try {
        Color(0xFF000000 or h.toLong(16))
    } catch (_: Exception) {
        null
    }
}

fun vibrate(context: Context) {
    try {
        val v = context.getSystemService(Context.VIBRATOR_SERVICE) as? Vibrator
        if (v != null && v.hasVibrator()) {
            v.vibrate(VibrationEffect.createOneShot(12, VibrationEffect.DEFAULT_AMPLITUDE))
        }
    } catch (_: Exception) {
    }
}

/** Load the user's chosen background (sampled down so huge photos stay safe). */
fun loadBackground(context: Context): Bitmap? {
    val f = File(context.filesDir, BG_FILE)
    if (!f.exists()) return null
    return try {
        val bounds = BitmapFactory.Options().apply { inJustDecodeBounds = true }
        BitmapFactory.decodeFile(f.absolutePath, bounds)
        var sample = 1
        val maxDim = 2048
        while ((bounds.outWidth / sample > maxDim) || (bounds.outHeight / sample > maxDim)) {
            sample *= 2
        }
        BitmapFactory.decodeFile(
            f.absolutePath,
            BitmapFactory.Options().apply { inSampleSize = sample },
        )
    } catch (_: Exception) {
        null
    }
}

/** Copy a picked image into app-private storage; returns success. */
fun saveBackgroundImage(context: Context, uri: Uri): Boolean {
    return try {
        val input = context.contentResolver.openInputStream(uri) ?: return false
        input.use { src ->
            File(context.filesDir, BG_FILE).outputStream().use { dst ->
                src.copyTo(dst)
            }
        }
        true
    } catch (_: Exception) {
        false
    }
}