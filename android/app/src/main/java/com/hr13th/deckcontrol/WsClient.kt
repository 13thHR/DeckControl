package com.hr13th.deckcontrol

import android.content.Context
import android.os.Handler
import android.os.Looper
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.Response
import okhttp3.WebSocket
import okhttp3.WebSocketListener
import org.json.JSONObject
import java.security.KeyStore
import java.security.cert.CertificateFactory
import java.security.cert.X509Certificate
import javax.net.ssl.SSLContext
import javax.net.ssl.TrustManagerFactory
import javax.net.ssl.X509TrustManager

/**
 * Encrypted (wss) control channel to the PC.
 *
 * Trust is pinned to the self-signed certificate bundled in `assets/cert`, so
 * the link is both encrypted and authenticated (the PC presents the matching
 * private key). Hostname verification is relaxed because the cert is pinned by
 * content rather than by DNS name (the PC's LAN IP can change).
 *
 * The client never throws into the UI: an empty/invalid host, a missing cert
 * asset or a dead PC all just schedule an automatic reconnect with backoff
 * (1s, 2s, 4s … capped at 10s) instead of crashing the app.
 */
class WsClient(
    private val context: Context,
    private val host: String,
    private val port: Int,
    private val token: String,
    private val onLayout: (String) -> Unit,
    private val onStatus: (Boolean) -> Unit,
    private val onPage: (Int) -> Unit,
) {
    private val main = Handler(Looper.getMainLooper())
    private var ws: WebSocket? = null
    private var retry: Runnable? = null
    private var retryDelayMs = 1_000L
    private var closing = false

    // Liveness heartbeat. The PC answers an application-level ping with a
    // pong. If pongs stop arriving the TCP socket is half-open — a "zombie"
    // that NAT timeouts, Wi-Fi Doze, sleep/resume or a VPN route change can
    // create silently — and the app would sit showing "connected" while
    // nothing works until it is restarted. So we probe periodically and, on
    // silence, drop the socket and reconnect instead.
    @Volatile
    private var lastPongMs = 0L
    private val heartbeat = object : Runnable {
        override fun run() {
            if (System.currentTimeMillis() - lastPongMs > HEARTBEAT_TIMEOUT_MS) {
                onHeartbeatTimeout()
                return
            }
            try {
                ws?.send("""{"v":2,"type":"ping"}""")
            } catch (_: Exception) {
            }
            main.postDelayed(this, HEARTBEAT_INTERVAL_MS)
        }
    }

    private val client: OkHttpClient by lazy {
        val tm = trustManager()
        val ctx = SSLContext.getInstance("TLS").apply { init(null, arrayOf(tm), null) }
        OkHttpClient.Builder()
            .sslSocketFactory(ctx.socketFactory, tm)
            .hostnameVerifier { _, _ -> true }
            .build()
    }

    /** Dial the PC. Never throws; a failure schedules an automatic retry. */
    fun connect() {
        closing = false
        cancelRetry()
        stopHeartbeat()
        if (host.isBlank()) return  // settings not filled in yet — nothing to dial
        try {
            val request = Request.Builder().url("wss://$host:$port/ws").build()
            ws = client.newWebSocket(request, listener)
        } catch (_: Exception) {
            // Bad host string, missing/corrupt cert asset, etc.: keep the app
            // alive and keep trying instead of crashing on the main thread.
            scheduleRetry()
        }
    }

    fun close() {
        closing = true
        cancelRetry()
        stopHeartbeat()
        try {
            ws?.close(1000, null)
        } catch (_: Exception) {
        }
        ws = null
    }

    fun sendPress(page: Int, key: Int) {
        val id = System.currentTimeMillis().toString()
        try {
            ws?.send("""{"v":2,"type":"press","id":"$id","page":$page,"key":$key}""")
        } catch (_: Exception) {
            // Socket already gone; the reconnect loop will restore it.
        }
    }

    private fun scheduleRetry() {
        if (closing) return
        cancelRetry()
        val r = Runnable { connect() }
        retry = r
        main.postDelayed(r, retryDelayMs)
        retryDelayMs = (retryDelayMs * 2).coerceAtMost(10_000L)
    }

    private fun cancelRetry() {
        retry?.let { main.removeCallbacks(it) }
        retry = null
    }

    private fun startHeartbeat() {
        stopHeartbeat()
        lastPongMs = System.currentTimeMillis()
        main.postDelayed(heartbeat, HEARTBEAT_INTERVAL_MS)
    }

    private fun stopHeartbeat() {
        main.removeCallbacks(heartbeat)
    }

    /** Pongs stopped arriving: the socket is a zombie. Drop it and dial fresh.
     *  A half-open socket may never deliver a clean onClosed, so the retry is
     *  scheduled directly instead of waiting for a callback that may not come. */
    private fun onHeartbeatTimeout() {
        stopHeartbeat()
        val stale = ws
        ws = null
        retryDelayMs = 1_000L
        main.post { onStatus(false) }
        try {
            stale?.close(1000, null)
        } catch (_: Exception) {
        }
        scheduleRetry()
    }

    private val listener = object : WebSocketListener() {
        override fun onOpen(webSocket: WebSocket, response: Response) {
            retryDelayMs = 1_000L
            main.post { onStatus(true) }
            startHeartbeat()
            try {
                webSocket.send("""{"v":2,"type":"hello","token":"$token","name":"android"}""")
            } catch (_: Exception) {
            }
        }

        override fun onMessage(webSocket: WebSocket, text: String) {
            try {
                val obj = JSONObject(text)
                when (obj.optString("type")) {
                    "layout" ->
                        // Callbacks mutate Compose state: hop to the main thread.
                        main.post { onLayout(text) }
                    "page" -> {
                        // PC asks us to show a page (deck next/prev action).
                        val idx = obj.optInt("page", -1)
                        if (idx >= 0) main.post { onPage(idx) }
                    }
                    "pong" ->
                        // Liveness proof: the PC is alive and this socket works.
                        lastPongMs = System.currentTimeMillis()
                }
            } catch (_: Exception) {
                // ignore malformed frames
            }
        }

        override fun onClosed(webSocket: WebSocket, code: Int, reason: String) {
            if (webSocket !== ws) return  // callback from a socket we already dropped
            stopHeartbeat()
            main.post { onStatus(false) }
            scheduleRetry()
        }

        override fun onFailure(webSocket: WebSocket, t: Throwable, response: Response?) {
            if (webSocket !== ws) return  // callback from a socket we already dropped
            stopHeartbeat()
            main.post { onStatus(false) }
            scheduleRetry()
        }
    }

    private fun trustManager(): X509TrustManager {
        val pem = context.assets.open("cert/deck-control.pem").readBytes()
        val cert = CertificateFactory.getInstance("X.509")
            .generateCertificate(pem.inputStream()) as X509Certificate
        val ks = KeyStore.getInstance(KeyStore.getDefaultType()).apply { load(null, null) }
        ks.setCertificateEntry("deck-control", cert)
        val tmf = TrustManagerFactory.getInstance(TrustManagerFactory.getDefaultAlgorithm())
            .apply { init(ks) }
        return tmf.trustManagers.first() as X509TrustManager
    }

    private companion object {
        const val HEARTBEAT_INTERVAL_MS = 10_000L
        const val HEARTBEAT_TIMEOUT_MS = 25_000L
    }
}