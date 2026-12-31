package com.hexora.harness

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.Service
import android.content.Intent
import android.Manifest
import android.content.ClipData
import android.content.ClipboardManager
import android.content.Context
import android.content.pm.PackageManager
import android.os.Bundle
import android.os.Handler
import android.os.IBinder
import android.os.Looper
import android.os.PowerManager
import android.os.VibrationEffect
import android.os.Vibrator
import android.os.VibratorManager
import android.speech.RecognitionListener
import android.speech.RecognizerIntent
import android.speech.SpeechRecognizer
import android.speech.tts.TextToSpeech
import android.speech.tts.UtteranceProgressListener
import android.util.Log
import java.io.BufferedReader
import java.util.Locale
import java.util.concurrent.CountDownLatch
import java.util.concurrent.atomic.AtomicReference
import com.google.mlkit.genai.prompt.Generation
import com.google.mlkit.genai.prompt.java.GenerativeModelFutures
import org.json.JSONArray
import org.json.JSONObject
import java.io.BufferedInputStream
import java.io.ByteArrayOutputStream
import java.io.File
import java.net.InetAddress
import java.net.ServerSocket
import java.net.Socket
import java.util.concurrent.Executors
import java.util.concurrent.TimeUnit
import java.util.concurrent.ArrayBlockingQueue
import java.util.concurrent.RejectedExecutionException
import java.util.concurrent.locks.ReentrantLock
import android.os.SystemClock
import java.net.SocketTimeoutException

/**
 * Pont natif de l'app unique Hexora Harness (sans OP15 Toolkit) : petit serveur HTTP loopback
 * 127.0.0.1:8790 qui expose AICore/Gemini Nano (ML Kit GenAI Prompt) et le root local (su).
 * Le backend du harnais appelle ces endpoints (/aicore/...), sur PC via adb forward tcp:8790 tcp:8790
 * ou directement une fois le backend embarque dans l'app.
 */
class BridgeService : Service() {
    // F1 : cycle de vie IPC hors du fil principal, et arret explicite sans nouvelle liaison.
    private val lifecycleIO = Executors.newSingleThreadExecutor()
    private val closing = java.util.concurrent.atomic.AtomicBoolean(false)
    private val listener = BridgeIO.Listener()
    @Volatile private var running = false
    // F3 : pool d'entree (en-tetes + operations courtes) distinct du pool long.
    private val workers = java.util.concurrent.ThreadPoolExecutor(
        4, 8, 60L, TimeUnit.SECONDS, ArrayBlockingQueue<Runnable>(16),
        java.util.concurrent.ThreadFactory { r -> Thread(r, "hexora-bridge-short").apply { isDaemon = true } },
        java.util.concurrent.ThreadPoolExecutor.AbortPolicy()
    )
    // F3 : file longue bornee ; rejet => 503, sans attendre dans le pool d'entree.
    private val longOps = java.util.concurrent.ThreadPoolExecutor(
        2, 2, 60L, TimeUnit.SECONDS, ArrayBlockingQueue<Runnable>(4),
        java.util.concurrent.ThreadFactory { r -> Thread(r, "hexora-bridge-long").apply { isDaemon = true } },
        java.util.concurrent.ThreadPoolExecutor.AbortPolicy()
    )
    private val closer = Executors.newSingleThreadScheduledExecutor { r ->
        Thread(r, "hexora-bridge-deadline").apply { isDaemon = true }
    }
    private val controlOps = Executors.newSingleThreadExecutor { r ->
        Thread(r, "hexora-bridge-control").apply { isDaemon = true }
    }
    private val aiCoreLogLock = Any()
    private val generationLock = ReentrantLock()
    private val clients = java.util.Collections.synchronizedSet(mutableSetOf<Socket>())
    @Volatile private var backendThread: Thread? = null
    private val suLock = ReentrantLock()
    @Volatile private var tts: TextToSpeech? = null
    @Volatile private var ttsReady = false
    private val ttsInitLatch = CountDownLatch(1)
    private var authToken: String = ""
    @Volatile private var rootAuthorized: Boolean? = null
    @Volatile private var listenActive = false
    @Volatile private var listenLatch: CountDownLatch? = null
    @Volatile private var listenResult: AtomicReference<String>? = null
    @Volatile private var activeRecognizer: SpeechRecognizer? = null

    companion object {
        const val PORT = 8790
        private const val TAG = "HexoraBridge"
        private const val HEADER_TIMEOUT_MS = 8000L
        private const val SHORT_DEADLINE_MS = 35000L
        private const val LONG_DEADLINE_MS = 240000L
        private const val AUTH_PREFS = "hexora_auth"
        private const val AUTH_KEY = "device_token"

        /** Jeton secret par installation : exigé par le pont 8790 ET le backend 4317. */
        fun getOrCreateToken(context: Context): String {
            val prefs = context.getSharedPreferences(AUTH_PREFS, Context.MODE_PRIVATE)
            var t = prefs.getString(AUTH_KEY, null)
            if (t.isNullOrBlank() || t.length < 32) {
                t = java.util.UUID.randomUUID().toString().replace("-", "") +
                    java.util.UUID.randomUUID().toString().replace("-", "")
                prefs.edit().putString(AUTH_KEY, t).apply()
            }
            return t
        }
    }

    override fun onCreate() {
        super.onCreate()
        authToken = getOrCreateToken(this)
        val nm = getSystemService(NotificationManager::class.java)
        nm.createNotificationChannel(NotificationChannel("bridge", "Pont natif Hexora", NotificationManager.IMPORTANCE_LOW))
        val notif = Notification.Builder(this, "bridge")
            .setSmallIcon(android.R.drawable.stat_sys_data_bluetooth)
            .setContentTitle("Hexora Harness")
            .setContentText("Pont natif actif (AICore / root)")
            .build()
        startForeground(2, notif)
        try {
            tts = TextToSpeech(applicationContext) { st ->
                ttsReady = (st == TextToSpeech.SUCCESS)
                if (ttsReady) {
                    try { tts?.language = Locale.FRENCH } catch (_: Exception) {}
                }
                ttsInitLatch.countDown()
            }
        } catch (_: Exception) { ttsInitLatch.countDown() }
        startServer()
        Thread({
            try { rootAuthorized = rootExec("id -u", 5000).trim() == "0" } catch (_: Exception) { rootAuthorized = false }
        }, "hexora-root-probe").start()
        ensureBackend()
        // A07 : superviseur backend (relance si Node meurt pendant que le service vit).
        Thread({
            var unhealthyStreak = 0
            while (running && !closing.get()) {
                try { Thread.sleep(10000L) } catch (_: InterruptedException) { break }
                if (!running || closing.get()) break
                val alive = backendProcessAlive()
                val healthy = alive && backendHealthy()
                if (healthy) {
                    unhealthyStreak = 0
                } else {
                    unhealthyStreak++
                    if (!alive || unhealthyStreak >= 3) {
                        Log.w(TAG, "backend absent (pid vivant=$alive, echecs=$unhealthyStreak) : relance superviseur")
                        unhealthyStreak = 0
                        ensureBackend()
                    }
                }
            }
        }, "hexora-backend-supervisor").start()
        // F1 : ne jamais attendre la liaison IPC sur le fil principal (onCreate).
        lifecycleIO.execute {
            if (closing.get()) return@execute
            try {
                val r = QwenProcessClient.ensureStarted(applicationContext)
                if (r.startsWith("erreur")) Log.e(TAG, "IPC initial indisponible: $r")
            } catch (t: Throwable) {
                Log.e(TAG, "qwen engine: ${t.message}")
            }
        }
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int = START_STICKY

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onDestroy() {
        running = false
        closing.set(true)
        try { lifecycleIO.shutdownNow() } catch (_: Throwable) {}
        // Ne pas attendre ici : onDestroy est sur le thread principal (risque d'ANR).
        QwenProcessClient.requestStop()
        // A12 : aucune lecture /proc ni kill bloquant sur le thread principal.
        Thread({
            runCatching {
                val pid = File(filesDir, "backend/backend.pid").readText().trim().toIntOrNull()
                if (pid != null && pid > 0) {
                    if (isBackendPid(pid)) android.system.Os.kill(pid, 15)
                    else Log.w(TAG, "backend pid $pid non confirme (cmdline/uid), pas de kill")
                }
            }
        }, "hexora-bridge-teardown").apply { isDaemon = true }.start()
        try { tts?.shutdown() } catch (_: Exception) {}
        listener.close()
        synchronized(clients) {
            for (c in clients) { try { c.close() } catch (_: Exception) {} }
            clients.clear()
        }
        workers.shutdownNow()
        longOps.shutdownNow()
        controlOps.shutdownNow()
        closer.shutdownNow()
        super.onDestroy()
    }

    private fun sendStatusAndClose(client: Socket, status: String, message: String) {
        val watchdog = runCatching {
            closer.schedule({ runCatching { client.close() } }, 2000L, TimeUnit.MILLISECONDS)
        }.getOrNull()
        try {
            val msg = message.toByteArray(Charsets.UTF_8)
            val out = client.getOutputStream()
            out.write("HTTP/1.1 $status\r\nContent-Type: text/plain; charset=utf-8\r\nContent-Length: ${msg.size}\r\nConnection: close\r\n\r\n".toByteArray(Charsets.US_ASCII))
            out.write(msg)
            out.flush()
        } catch (_: Exception) {
        } finally {
            watchdog?.cancel(false)
            try { client.close() } catch (_: Exception) {}
        }
    }

    private fun startServer() {
        if (running) return
        running = true
        Thread({
            try {
                val ss = ServerSocket(PORT, 16, InetAddress.getByName("127.0.0.1"))
                if (!listener.register(ss)) return@Thread
                while (running) {
                    val client = try { ss.accept() } catch (_: Exception) { break }
                    val acceptedAt = SystemClock.elapsedRealtime()
                    try {
                        clients.add(client)
                        if (!running) {
                            clients.remove(client)
                            try { client.close() } catch (_: Exception) {}
                            break
                        }
                        try {
                            client.soTimeout = HEADER_TIMEOUT_MS.toInt()
                            workers.execute { handle(client, acceptedAt) }
                        } catch (e: RejectedExecutionException) {
                            clients.remove(client)
                            sendStatusAndClose(client, "503 Service Unavailable", "pont occupe")
                        }
                    } catch (_: Exception) {
                        clients.remove(client)
                        try { client.close() } catch (_: Exception) {}
                    }
                }
            } catch (e: Exception) {
                Log.e(TAG, "serveur: ${e.message}")
            } finally {
                running = false
                listener.close()
            }
        }, "hexora-bridge-accept").start()
    }

    private fun isLongRequest(method: String, path: String): Boolean = when (path) {
        "/qwen/complete", "/qwen/start", "/qwen/vision/ensure",
        "/root/status", "/root/exec", "/root/write",
        "/ui/act", "/screen/frame", "/ocr", "/diag/sample",
        "/oem/listen", "/oem/speak", "/oem/boost", "/oem/overlay", "/oem/open_app",
        "/aicore/generate", "/aicore/summarize", "/aicore/proofread", "/aicore/rewrite",
        "/aiunit/translate" -> true
        else -> false
    }

    private fun readHeaders(input: BufferedInputStream, socket: Socket, deadlineMs: Long): String? {
        val buf = ByteArrayOutputStream()
        var state = 0
        while (buf.size() < 16384) {
            val rem = deadlineMs - SystemClock.elapsedRealtime()
            if (rem <= 0) throw SocketTimeoutException("en-tetes hors delai")
            socket.soTimeout = rem.coerceAtMost(1000L).toInt().coerceAtLeast(1)
            val b = try { input.read() } catch (e: SocketTimeoutException) {
                if (SystemClock.elapsedRealtime() >= deadlineMs) throw e
                continue
            }
            if (b < 0) {
                if (buf.size() == 0) return null
                throw BridgeIO.ProtocolError(431)
            }
            buf.write(b)
            state = when {
                (state == 0 || state == 2) && b == '\r'.code -> state + 1
                (state == 1 || state == 3) && b == '\n'.code -> state + 1
                b == '\r'.code -> 1
                else -> 0
            }
            if (state == 4) break
        }
        if (state != 4) throw BridgeIO.ProtocolError(431)
        return buf.toString("UTF-8").trimEnd()
    }

    private fun readBody(input: BufferedInputStream, socket: Socket, size: Int, deadlineMs: Long): ByteArray {
        if (size < 0 || size > 1_000_000) throw BridgeIO.ProtocolError(413)
        val bytes = ByteArray(size)
        var off = 0
        while (off < size) {
            val rem = deadlineMs - SystemClock.elapsedRealtime()
            if (rem <= 0) throw SocketTimeoutException("corps hors delai")
            socket.soTimeout = rem.coerceAtMost(1000L).toInt().coerceAtLeast(1)
            val n = try { input.read(bytes, off, size - off) } catch (e: SocketTimeoutException) {
                if (SystemClock.elapsedRealtime() >= deadlineMs) throw e
                continue
            }
            if (n < 0) throw BridgeIO.ProtocolError(400)
            off += n
        }
        return bytes
    }

    private fun handle(socket: Socket, acceptedAt: Long) {
        var transferred = false
        try {
            val headerDeadline = acceptedAt + HEADER_TIMEOUT_MS
            val input = BufferedInputStream(socket.getInputStream())
            val header = readHeaders(input, socket, headerDeadline) ?: return
            val lines = header.split("\r\n")
            val first = lines[0].split(" ")
            if (first.size < 2) return
            val method = first[0].uppercase()
            val path = first[1].substringBefore('?')
            var contentLength: Int? = null
            var suppliedToken = ""
            for (i in 1 until lines.size) {
                val idx = lines[i].indexOf(':')
                if (idx <= 0) continue
                val name = lines[i].substring(0, idx).trim()
                val value = lines[i].substring(idx + 1).trim()
                if (name.equals("content-length", true)) {
                    if (contentLength != null) throw BridgeIO.ProtocolError(400)
                    contentLength = value.toIntOrNull()?.takeIf { it >= 0 } ?: throw BridgeIO.ProtocolError(400)
                } else if (name.equals("transfer-encoding", true)) {
                    throw BridgeIO.ProtocolError(400)
                } else if (name.equals("x-hexora-token", true)) {
                    suppliedToken = value
                }
            }
            if (!java.security.MessageDigest.isEqual(suppliedToken.toByteArray(Charsets.UTF_8), authToken.toByteArray(Charsets.UTF_8))) {
                sendStatusAndClose(socket, "401 Unauthorized", "token requis")
                return
            }
            val bodyDeadline = acceptedAt + HEADER_TIMEOUT_MS + 10000L
            val bodyBytes = readBody(input, socket, contentLength ?: 0, bodyDeadline)
            // Toute action POST/PUT/PATCH exige un objet JSON explicite : pas de corps vide
            // silencieusement converti en {} qui déclencherait des valeurs par défaut.
            if (method in setOf("POST", "PUT", "PATCH") && bodyBytes.isEmpty()) throw BridgeIO.ProtocolError(400)
            val body = String(bodyBytes, Charsets.UTF_8)
            val args = try { if (body.isBlank()) JSONObject() else JSONObject(body) } catch (_: Exception) { throw BridgeIO.ProtocolError(400) }

            val control = path == "/qwen/stop"
            val long = isLongRequest(method, path) || control
            val totalDeadline = acceptedAt + if (long) LONG_DEADLINE_MS else SHORT_DEADLINE_MS
            val remaining = totalDeadline - SystemClock.elapsedRealtime()
            if (remaining <= 0) {
                sendStatusAndClose(socket, "503 Service Unavailable", "delai absolu depasse")
                return
            }
            val timer = closer.schedule({
                runCatching { socket.close() }
                if (path == "/qwen/complete") {
                    runCatching { QwenProcessClient.cancelGeneration(applicationContext) }
                }
            }, remaining, TimeUnit.MILLISECONDS)
            if (control) {
                try {
                    controlOps.execute { runOwned(socket, timer, totalDeadline, method, path, args) }
                    transferred = true
                } catch (e: RejectedExecutionException) {
                    timer.cancel(false)
                    sendStatusAndClose(socket, "503 Service Unavailable", "controle sature")
                }
                return
            }
            if (long) {
                try {
                    longOps.execute { runOwned(socket, timer, totalDeadline, method, path, args) }
                    transferred = true
                } catch (e: RejectedExecutionException) {
                    timer.cancel(false)
                    sendStatusAndClose(socket, "503 Service Unavailable", "file longue saturee")
                }
                return
            }
            try {
                socket.soTimeout = remaining.coerceAtMost(Int.MAX_VALUE.toLong()).toInt()
                executeRequest(socket, method, path, args, totalDeadline)
            } finally {
                timer.cancel(false)
            }
        } catch (e: BridgeIO.ProtocolError) {
            val status = when (e.status) {
                413 -> "413 Payload Too Large"
                431 -> "431 Request Header Fields Too Large"
                else -> "400 Bad Request"
            }
            runCatching {
                socket.getOutputStream().write(
                    "HTTP/1.1 $status\r\nConnection: close\r\nContent-Length: 0\r\n\r\n".toByteArray(Charsets.US_ASCII)
                )
            }
        } catch (e: SocketTimeoutException) {
            sendStatusAndClose(socket, "408 Request Timeout", "delai depasse")
        } catch (e: Exception) {
            Log.e(TAG, "handle: ${e.message}")
        } finally {
            if (!transferred) {
                clients.remove(socket)
                try { socket.close() } catch (_: Exception) {}
            }
        }
    }

    private fun runOwned(socket: Socket, timer: java.util.concurrent.ScheduledFuture<*>, deadlineMs: Long,
                          method: String, path: String, args: JSONObject) {
        try {
            val rem = deadlineMs - SystemClock.elapsedRealtime()
            if (rem <= 0) throw SocketTimeoutException("delai absolu depasse")
            socket.soTimeout = rem.coerceAtMost(Int.MAX_VALUE.toLong()).toInt()
            executeRequest(socket, method, path, args, deadlineMs)
        } catch (e: BridgeIO.ProtocolError) {
            val status = when (e.status) {
                413 -> "413 Payload Too Large"
                431 -> "431 Request Header Fields Too Large"
                else -> "400 Bad Request"
            }
            runCatching { socket.getOutputStream().write("HTTP/1.1 $status\r\nConnection: close\r\nContent-Length: 0\r\n\r\n".toByteArray(Charsets.US_ASCII)) }
        } catch (e: SocketTimeoutException) {
            sendStatusAndClose(socket, "408 Request Timeout", "delai absolu depasse")
        } catch (e: Exception) {
            Log.e(TAG, "long: ${e.message}")
        } finally {
            timer.cancel(false)
            clients.remove(socket)
            try { socket.close() } catch (_: Exception) {}
        }
    }

    private fun writeTextResponse(socket: Socket, status: String, type: String, text: String) {
        val out = socket.getOutputStream()
        val bytes = text.toByteArray(Charsets.UTF_8)
        val resp = "HTTP/1.1 $status\r\nContent-Type: $type\r\nContent-Length: ${bytes.size}\r\nConnection: close\r\n\r\n"
        out.write(resp.toByteArray(Charsets.US_ASCII))
        out.write(bytes)
        out.flush()
    }

    private fun executeRequest(socket: Socket, method: String, path: String, args: JSONObject, deadlineMs: Long) {
        if (SystemClock.elapsedRealtime() > deadlineMs) throw SocketTimeoutException("delai absolu depasse")
        val out = socket.getOutputStream()
        // F3 : admission exclusive de la generation tant que l'equivalence concurrente reste inconnue.
        if (method == "POST" && path == "/qwen/complete") {
            if (!generationLock.tryLock()) {
                sendStatusAndClose(socket, "503 Service Unavailable", "generation deja en cours")
                return
            }
            try {
                val text = qwenComplete(args, deadlineMs)
                if (SystemClock.elapsedRealtime() > deadlineMs) throw SocketTimeoutException("delai absolu depasse")
                writeTextResponse(socket, "200 OK", "text/plain; charset=utf-8", text)
            } finally {
                generationLock.unlock()
            }
            return
        }
        // Capture ecran PNG brute (miroir /api/screen/frame du backend)
            if (method == "GET" && path == "/screen/frame") {
                val png = captureScreen()
                if (png == null) {
                    val msg = "capture indisponible".toByteArray(Charsets.UTF_8)
                    out.write("HTTP/1.1 503 Service Unavailable\r\nContent-Type: text/plain\r\nContent-Length: ${msg.size}\r\nConnection: close\r\n\r\n".toByteArray(Charsets.US_ASCII))
                    out.write(msg); out.flush(); return
                }
                out.write("HTTP/1.1 200 OK\r\nContent-Type: image/png\r\nContent-Length: ${png.size}\r\nConnection: close\r\n\r\n".toByteArray(Charsets.US_ASCII))
                out.write(png); out.flush(); return
            }

            var status = "200 OK"
            var type = "text/plain; charset=utf-8"
            var text: String
            when {
                method == "GET" && path == "/health" -> {
                    type = "application/json"
                    val aicorePackage = try { packageManager.getPackageInfo("com.google.android.aicore", 0); true } catch (_: Exception) { false }
                    val rootBinary = listOf("/product/bin/su", "/system/bin/su", "/system/xbin/su", "/sbin/su", "/vendor/bin/su").any { File(it).exists() }
                    val o = JSONObject()
                        .put("ok", true).put("service", "hexora-bridge")
                        .put("aicore", aicorePackage).put("aicorePackage", aicorePackage)
                        .put("aicoreAvailable", if (aicorePackage) "unknown" else "unavailable")
                        .put("root", rootBinary).put("rootBinary", rootBinary)
                        .put("rootAuthorized", rootAuthorized ?: JSONObject.NULL)
                    text = o.toString()
                }
                method == "GET" && path == "/qwen/status" -> text = QwenProcessClient.status(applicationContext)
                method == "POST" && path == "/qwen/vision/ensure" -> text = QwenProcessClient.ensureVision(applicationContext)
                method == "POST" && path == "/qwen/start" -> {
                    QwenProcessClient.ensureStarted(applicationContext)
                    text = "démarrage demandé\n" + QwenProcessClient.status(applicationContext)
                }
                method == "POST" && path == "/qwen/stop" -> {
                    val waitMs = args.optLong("wait_ms", 0L).coerceIn(0L, 30000L)
                    text = QwenProcessClient.stop(applicationContext, waitMs)
                }
                method == "POST" && path == "/qwen/cancel" -> {
                    QwenProcessClient.cancelGeneration(applicationContext)
                    text = "annulation de génération demandée"
                }
                method == "GET" && path == "/qwen/telemetry" -> { type = "application/json"; text = QwenProcessClient.telemetry(applicationContext) }
                method == "POST" && path == "/qwen/telemetry/reset" -> text = QwenProcessClient.resetTelemetry(applicationContext)
                method == "POST" && path == "/qwen/route-trace" -> text = QwenProcessClient.setHandoffTrace(applicationContext, requireBool(args, "enable"), args.optBoolean("top8", false))
                method == "GET" && path == "/qwen/route-trace" -> { type = "application/json"; text = QwenProcessClient.handoffTraceSummary(applicationContext) }
                method == "GET" && path == "/diag/sample" -> { type = "application/json"; text = diagSample() }
                method == "GET" && path == "/ui/observe" -> text = observeUi().toString()
                method == "POST" && path == "/ui/act" -> text = uiAct(args)
                method == "GET" && path == "/aicore/status" -> { type = "application/json"; text = aiCoreStatus() }
                method == "GET" && path == "/aicore/trials" -> { type = "application/json"; text = aiCoreTrials() }
                method == "POST" && path == "/aicore/generate" -> text = aiCoreGenerate(requiredString(args, "prompt"))
                method == "POST" && path == "/aicore/summarize" -> text = aiCoreGenerate("Résume en français en 3 points maximum le texte suivant. Réponds uniquement par le résumé, sans préambule :\n\n" + requiredString(args, "text"))
                method == "POST" && path == "/aicore/proofread" -> text = aiCoreGenerate("Corrige l'orthographe et la grammaire de ce texte français sans le réécrire ni commenter. Réponds uniquement par le texte corrigé :\n\n" + requiredString(args, "text"))
                method == "POST" && path == "/aicore/rewrite" -> text = aiCoreGenerate("Reformule ce texte français sans changer le sens ni les faits. Réponds uniquement par le texte reformulé :\n\n" + requiredString(args, "text"))
                method == "GET" && path == "/root/status" -> text = rootExec("id; getenforce; (magisk -v 2>/dev/null || true)", 8000)
                method == "POST" && path == "/root/exec" -> text = rootExec(requiredString(args, "cmd"), 20000)
                method == "POST" && path == "/root/write" -> text = rootWrite(requiredString(args, "path"), args.optString("contentBase64", ""))
                method == "POST" && path == "/oem/speak" -> text = oemSpeak(requiredString(args, "text"))
                method == "POST" && path == "/oem/speak/stop" -> { tts?.stop(); text = "Arrêt TTS demandé." }
                method == "GET" && path == "/oem/thermal" -> text = oemThermal()
                method == "POST" && path == "/oem/vibrate" -> text = oemVibrate(args.optLong("ms", 400))
                method == "POST" && path == "/oem/notify" -> text = oemNotify(args.optString("title", "Hexora"), requiredString(args, "text", allowBlank = true))
                method == "POST" && path == "/oem/open_app" -> text = oemOpenApp(requiredString(args, "package"))
                method == "POST" && path == "/oem/getprop" -> text = oemGetprop(requiredString(args, "key"))
                method == "POST" && path == "/ocr" -> text = ocrImage(requiredString(args, "imageBase64"))
                method == "GET" && path == "/aiunit/status" -> text = aiunitStatus()
                method == "POST" && path == "/aiunit/translate" -> text = OemTranslate.request(this, requiredString(args, "text"))
                method == "POST" && path == "/oem/listen" -> text = oemListen(args.optLong("timeout_ms", 12000), args.optString("language", "fr-FR"))
                method == "POST" && path == "/oem/listen/cancel" -> { cancelListen(); text = "Annulation STT demandée." }
                method == "POST" && path == "/oem/boost" -> text = oemBoost(requireBool(args, "enable"))
                method == "POST" && path == "/oem/overlay" -> text = oemOverlay(requireBool(args, "enable"))
                (method == "GET" || method == "POST") && path == "/oem/clipboard/get" -> text = oemClipboardGet()
                method == "POST" && path == "/oem/clipboard/set" -> text = oemClipboardSet(requiredString(args, "text", allowBlank = true))
                else -> { status = "404 Not Found"; text = "endpoint inconnu" }
            }
            val bytes = text.toByteArray(Charsets.UTF_8)
            if (SystemClock.elapsedRealtime() > deadlineMs) throw SocketTimeoutException("delai absolu depasse")
            val resp = "HTTP/1.1 $status\r\nContent-Type: $type\r\nContent-Length: ${bytes.size}\r\nConnection: close\r\n\r\n"
            out.write(resp.toByteArray(Charsets.US_ASCII))
            out.write(bytes)
            out.flush()
    }

    private fun requiredString(args: JSONObject, key: String, allowBlank: Boolean = false): String {
        if (!args.has(key) || args.isNull(key)) throw BridgeIO.ProtocolError(400)
        val v = args.opt(key)
        if (v !is String) throw BridgeIO.ProtocolError(400)
        if (!allowBlank && v.isBlank()) throw BridgeIO.ProtocolError(400)
        return v
    }

    private fun requireBool(args: JSONObject, key: String): Boolean {
        if (!args.has(key) || args.isNull(key)) throw BridgeIO.ProtocolError(400)
        return when (val v = args.opt(key)) {
            is Boolean -> v
            is String -> when (v.trim().lowercase()) {
                "true" -> true
                "false" -> false
                else -> throw BridgeIO.ProtocolError(400)
            }
            else -> throw BridgeIO.ProtocolError(400)
        }
    }

    // ---------- Boucle d'action Android : observer -> agir une fois -> revérifier ----------
    private fun focusLine(): String = rootExec(
        "dumpsys window 2>/dev/null | grep -E 'mCurrentFocus|mFocusedApp' | head -n 2", 4000
    ).trim()

    private fun observeUi(): JSONObject {
        val focus = focusLine()
        val path = "/data/local/tmp/hexora_ui_${System.nanoTime()}.xml"
        val dump = rootExec("uiautomator dump $path >/dev/null 2>&1; cat $path 2>/dev/null; rm -f $path", 12000)
        val nodes = JSONArray()
        var total = 0
        if (dump.contains("<hierarchy")) {
            try {
                val p = org.xmlpull.v1.XmlPullParserFactory.newInstance().newPullParser()
                p.setInput(java.io.StringReader(dump))
                var ev = p.eventType
                while (ev != org.xmlpull.v1.XmlPullParser.END_DOCUMENT) {
                    if (ev == org.xmlpull.v1.XmlPullParser.START_TAG && p.name == "node") {
                        total++
                        if (nodes.length() < 200) {
                            fun a(n: String) = p.getAttributeValue(null, n) ?: ""
                            val o = JSONObject()
                            o.put("text", a("text"))
                            o.put("desc", a("content-desc"))
                            o.put("id", a("resource-id"))
                            o.put("cls", a("class"))
                            o.put("bounds", a("bounds"))
                            o.put("clickable", a("clickable") == "true")
                            o.put("enabled", a("enabled") == "true")
                            nodes.put(o)
                        }
                    }
                    ev = p.next()
                }
            } catch (_: Exception) {}
        }
        return JSONObject().put("focus", focus).put("nodeCount", total).put("nodes", nodes)
    }

    private fun boundsCenter(bounds: String): Pair<Int, Int>? {
        val m = Regex("\\[(\\d+),(\\d+)\\]\\[(\\d+),(\\d+)\\]").find(bounds) ?: return null
        val v = m.groupValues
        val x1 = v[1].toIntOrNull() ?: return null
        val y1 = v[2].toIntOrNull() ?: return null
        val x2 = v[3].toIntOrNull() ?: return null
        val y2 = v[4].toIntOrNull() ?: return null
        return ((x1 + x2) / 2) to ((y1 + y2) / 2)
    }

    private fun findTarget(obs: JSONObject, key: String, value: String): Triple<Int, Int, String>? {
        val nodes = obs.optJSONArray("nodes") ?: return null
        for (i in 0 until nodes.length()) {
            val o = nodes.optJSONObject(i) ?: continue
            val v = o.optString(key)
            if (v.isBlank()) continue
            if (v == value || (key == "text" && v.contains(value, ignoreCase = true))) {
                val c = boundsCenter(o.optString("bounds")) ?: continue
                return Triple(c.first, c.second, o.optString("bounds"))
            }
        }
        return null
    }

    private fun shQuote(s: String): String = "'" + s.replace("'", "'\\''") + "'"

    private fun uiAct(args: JSONObject): String {
        val action = requiredString(args, "action").trim().lowercase()
        val expect = args.optString("expectPackage", "").trim()
        val before = observeUi()
        val beforeFocus = before.optString("focus")
        if (expect.isNotEmpty() && !beforeFocus.contains(expect, ignoreCase = true)) {
            return JSONObject().put("executed", false).put("reason", "paquet attendu absent du focus")
                .put("beforeFocus", beforeFocus).toString()
        }
        val require = args.optString("require", "").trim()
        if (require.isNotEmpty() && !uiContains(before, require)) {
            return JSONObject().put("executed", false).put("reason", "precondition absente: $require")
                .put("beforeFocus", beforeFocus).toString()
        }
        var targetDesc = ""
        val cmd: String
        when (action) {
            "tap" -> {
                if (!args.has("x") || !args.has("y")) throw BridgeIO.ProtocolError(400)
                val x = args.optInt("x", Int.MIN_VALUE)
                val y = args.optInt("y", Int.MIN_VALUE)
                if (x == Int.MIN_VALUE || y == Int.MIN_VALUE || x < 0 || y < 0) throw BridgeIO.ProtocolError(400)
                cmd = "input tap $x $y"
                targetDesc = "x=$x y=$y"
            }
            "tap_text", "tap_desc", "tap_id" -> {
                val key = when (action) { "tap_text" -> "text"; "tap_desc" -> "desc"; else -> "id" }
                val value = requiredString(args, key)
                val t = findTarget(before, key, value)
                    ?: return JSONObject().put("executed", false).put("reason", "cible introuvable: $key=$value")
                        .put("beforeFocus", beforeFocus).toString()
                cmd = "input tap ${t.first} ${t.second}"
                targetDesc = "$key=$value centre=${t.first},${t.second} bounds=${t.third}"
            }
            "text" -> {
                val text = requiredString(args, "text", allowBlank = true)
                cmd = "input text " + shQuote(text.replace(" ", "%s"))
                targetDesc = "texte (${text.length} car.)"
            }
            "key" -> {
                val code = requiredString(args, "key")
                if (!Regex("[A-Z0-9_]+").matches(code)) throw BridgeIO.ProtocolError(400)
                cmd = "input keyevent $code"
                targetDesc = "keyevent $code"
            }
            else -> throw BridgeIO.ProtocolError(400)
        }
        val out = rootExec(cmd, 8000).trim()
        Thread.sleep(600)
        var after = observeUi()
        val executed = !out.startsWith("Erreur") && !out.contains("timeout", ignoreCase = true)
        val verifyText = args.optString("verify", "").trim()
        var verified: Boolean? = null
        if (verifyText.isNotEmpty()) {
            val timeout = args.optLong("verify_ms", 2500L).coerceIn(200L, 10000L)
            val deadline = System.currentTimeMillis() + timeout
            while (true) {
                if (uiContains(after, verifyText)) { verified = true; break }
                if (System.currentTimeMillis() >= deadline) { verified = false; break }
                Thread.sleep(250)
                after = observeUi()
            }
        }
        val res = JSONObject().put("executed", executed).put("action", action).put("target", targetDesc)
            .put("out", out.take(200)).put("beforeFocus", beforeFocus)
            .put("afterFocus", after.optString("focus")).put("afterNodes", after.optInt("nodeCount"))
        if (verifyText.isNotEmpty()) res.put("verify", verifyText).put("verified", verified ?: false)
        return res.toString()
    }

    private fun uiContains(obs: JSONObject, needle: String): Boolean {
        val nodes = obs.optJSONArray("nodes") ?: return false
        for (i in 0 until nodes.length()) {
            val o = nodes.optJSONObject(i) ?: continue
            if (o.optString("text").contains(needle, ignoreCase = true) ||
                o.optString("desc").contains(needle, ignoreCase = true) ||
                o.optString("id").contains(needle, ignoreCase = true)) return true
        }
        return false
    }

    // ---------- Mesure complète Qwen4 (TTFT / décodage / jetons / fin) via l'API locale ----------
    private fun qwenComplete(args: JSONObject, deadlineMs: Long = Long.MAX_VALUE): String {
        val prompt = requiredString(args, "prompt")
        // Limite relevee a 512 jetons (l'ancien plafond 128 tronquait les demandes 150/256).
        val maxTokens = args.optInt("max_tokens", 64).coerceIn(1, 512)
        val rawTemp = args.optDouble("temperature", 0.6)
        // Rapport 43 : refuser temperature 0 (mode deterministe non supporte par ce pont).
        if (rawTemp.isNaN() || rawTemp <= 0.0 || rawTemp > 2.0) throw BridgeIO.ProtocolError(400)
        val temperature = rawTemp.toFloat()
        val nowRem = { (deadlineMs - SystemClock.elapsedRealtime()).coerceAtLeast(1L) }
        var conn: java.net.HttpURLConnection? = null
        try {
            if (deadlineMs - SystemClock.elapsedRealtime() <= 0) throw SocketTimeoutException("delai absolu depasse")
            val body = JSONObject()
                .put("model", "qwen4-les-hexagon.gguf")
                .put("stream", true)
                .put("stream_options", JSONObject().put("include_usage", true))
                .put("messages", JSONArray().put(JSONObject().put("role", "user").put("content", prompt)))
                .put("max_tokens", maxTokens)
                .put("temperature", temperature)
                .put("chat_template_kwargs", JSONObject().put("enable_thinking", false))
            // A02 : n'envoyer la cle locale que si le processus :qwen confirme son API prete
            // (donc possesseur effectif du port 8080 dans notre processus dedie).
            val qwenStatus = QwenProcessClient.status(applicationContext)
            val qwenState = qwenStatus.lineSequence().firstOrNull()?.trim() ?: ""
            if (!qwenState.startsWith("prêt")) {
                return JSONObject().put("ok", false)
                    .put("error", "moteur Qwen non prêt: ${qwenState.take(160)}").toString()
            }
            val c = java.net.URL("http://127.0.0.1:8080/v1/chat/completions").openConnection() as java.net.HttpURLConnection
            conn = c
            c.requestMethod = "POST"
            c.doOutput = true
            c.connectTimeout = nowRem().coerceAtMost(5000L).toInt()
            c.readTimeout = nowRem().coerceAtMost(180000L).toInt()
            c.setRequestProperty("Content-Type", "application/json")
            val qwenKey = QwenProcessClient.currentLocalApiKey(applicationContext)
            if (qwenKey.isEmpty()) return JSONObject().put("ok", false)
                .put("error", "clé API locale Qwen indisponible").toString()
            c.setRequestProperty("Authorization", "Bearer $qwenKey")
            val t0 = System.nanoTime()
            c.outputStream.use { it.write(body.toString().toByteArray(Charsets.UTF_8)) }
            val code = c.responseCode
            if (code != 200) {
                val err = runCatching { c.errorStream?.bufferedReader()?.use { r -> (r.readLine() ?: "").take(300) } ?: "" }.getOrDefault("")
                return JSONObject().put("ok", false).put("http", code).put("error", err).toString()
            }
            var ttftMs: Long? = null
            var firstNs = 0L
            var lastNs = 0L
            var contentEvents = 0
            var sawDone = false
            val sb = StringBuilder()
            var usage: JSONObject? = null
            var finish: String? = null
            c.inputStream.bufferedReader(Charsets.UTF_8).use { br ->
                while (true) {
                    if (deadlineMs != Long.MAX_VALUE && SystemClock.elapsedRealtime() > deadlineMs) throw SocketTimeoutException("delai absolu depasse")
                    val line = br.readLine() ?: break
                    if (!line.startsWith("data:")) continue
                    val payload = line.substring(5).trim()
                    if (payload == "[DONE]") { sawDone = true; break }
                    if (payload.isEmpty()) continue
                    // Un evenement illisible signifie du texte perdu : echec explicite, pas une reponse incomplete.
                    val d = try { JSONObject(payload) } catch (_: Exception) {
                        throw java.io.IOException("evenement SSE illisible")
                    }
                    val choices = d.optJSONArray("choices")
                    if (choices != null && choices.length() > 0) {
                        val ch = choices.optJSONObject(0)
                        if (ch != null) {
                            if (!ch.isNull("finish_reason")) {
                                val fr = ch.optString("finish_reason")
                                if (fr.isNotEmpty()) finish = fr
                            }
                            val delta = ch.optJSONObject("delta")
                            val content = if (delta == null || delta.isNull("content")) "" else delta.optString("content")
                            if (content.isNotEmpty()) {
                                val now = System.nanoTime()
                                if (ttftMs == null) { firstNs = now; ttftMs = (now - t0) / 1_000_000L }
                                lastNs = now
                                contentEvents++
                                sb.append(content)
                            }
                        }
                    }
                    val u = d.optJSONObject("usage")
                    if (u != null) usage = u
                }
            }
            val totalMs = (System.nanoTime() - t0) / 1_000_000L
            if (!sawDone) {
                return JSONObject().put("ok", false).put("error", "flux tronque sans marqueur [DONE]")
                    .put("text", sb.toString()).put("finish_reason", finish ?: JSONObject.NULL)
                    .put("content_events", contentEvents).put("total_ms", totalMs).toString()
            }
            val pt: Int? = usage?.optInt("prompt_tokens", -1)?.takeIf { it >= 0 }
            val ct: Int? = usage?.optInt("completion_tokens", -1)?.takeIf { it >= 0 }
            // Correction du biais : N jetons visibles sur un événement chacun donnent N-1 intervalles.
            val decodeMs: Long? = if (ttftMs != null && contentEvents >= 2 && lastNs > firstNs)
                (lastNs - firstNs) / 1_000_000L else null
            val decodeTps: Double? = if (decodeMs != null && decodeMs > 0)
                (contentEvents - 1) * 1000.0 / decodeMs else null
            val prefillTps: Double? = if (ttftMs != null && ttftMs > 0 && pt != null)
                pt * 1000.0 / ttftMs else null
            val o = JSONObject().put("ok", true).put("text", sb.toString())
                .put("finish_reason", finish ?: JSONObject.NULL)
                .put("prompt_tokens", pt ?: JSONObject.NULL).put("completion_tokens", ct ?: JSONObject.NULL)
                .put("content_events", contentEvents)
                .put("ttft_ms", ttftMs ?: JSONObject.NULL)
                .put("decode_ms", decodeMs ?: JSONObject.NULL)
                .put("total_ms", totalMs)
                .put("prefill_tps", prefillTps?.let { Math.round(it * 100) / 100.0 } ?: JSONObject.NULL)
                .put("decode_tps", decodeTps?.let { Math.round(it * 100) / 100.0 } ?: JSONObject.NULL)
                .put("decode_tps_methode", "intervalles_visibles")
            runCatching { o.put("natif", JSONObject(QwenProcessClient.telemetry(applicationContext))) }
            return o.toString()
        } catch (e: Exception) {
            return JSONObject().put("ok", false).put("error", "${e.javaClass.simpleName}: ${e.message}").toString()
        } finally {
            try { conn?.disconnect() } catch (_: Exception) {}
        }
    }

    // ---------- AICore / Gemini Nano (ML Kit GenAI Prompt 1.0.0-beta2) ----------
    private fun aiCoreModel(): GenerativeModelFutures =
        GenerativeModelFutures.from(Generation.getClient())

    private fun pkgVersion(pkg: String): String? = try {
        packageManager.getPackageInfo(pkg, 0).versionName
    } catch (_: Exception) { null }

    private fun appImportance(): Int = try {
        val am = getSystemService(android.app.ActivityManager::class.java)
        am?.runningAppProcesses?.firstOrNull { it.pid == android.os.Process.myPid() }?.importance ?: 1000
    } catch (_: Exception) { -1 }

    private fun aiCoreMeta(o: JSONObject) {
        o.put("provider", "aicore-mlkit")
        o.put("schema", 1)
        o.put("time_ms", System.currentTimeMillis())
        o.put("android", android.os.Build.VERSION.RELEASE)
        o.put("sdk", android.os.Build.VERSION.SDK_INT)
        o.put("aicorePackage", pkgVersion("com.google.android.aicore") ?: JSONObject.NULL)
        o.put("mlkit", "genai-prompt:1.0.0-beta2")
        o.put("client", "GenerativeModelFutures")
        o.put("activityImportance", appImportance())
        o.put("activityVisible", appImportance() <= 200)
    }

    /** Journal local borne (50 essais) : metadonnees et resultat, jamais le prompt. */
    private fun recordAiCoreTrial(o: JSONObject) {
        synchronized(aiCoreLogLock) {
            try {
                val f = File(filesDir, "aicore_trials.jsonl")
                f.appendText(o.toString() + "\n")
                if (f.length() > 32768) {
                    val tail = f.readLines().takeLast(50)
                    f.writeText(tail.joinToString("\n") + "\n")
                }
            } catch (_: Exception) {}
        }
    }

    private fun aiCoreTrials(): String {
        val arr = JSONArray()
        synchronized(aiCoreLogLock) {
            try {
                val f = File(filesDir, "aicore_trials.jsonl")
                if (f.exists()) {
                    f.readLines().takeLast(50).forEach { line ->
                        try { arr.put(JSONObject(line)) } catch (_: Exception) {}
                    }
                }
            } catch (_: Exception) {}
        }
        return arr.toString()
    }

    private fun aiCoreStatus(): String {
        val o = JSONObject().apply { aiCoreMeta(this) }
        return try {
            val m = aiCoreModel()
            val start = System.currentTimeMillis()
            val v = m.checkStatus().get(15, TimeUnit.SECONDS)
            val elapsed = System.currentTimeMillis() - start
            val name = when (v) { 0 -> "UNAVAILABLE"; 1 -> "DOWNLOADABLE"; 2 -> "DOWNLOADING"; 3 -> "AVAILABLE"; else -> "UNKNOWN" }
            o.put("state", name).put("code", v).put("durationMs", elapsed).put("errorCode", JSONObject.NULL)
            recordAiCoreTrial(o)
            o.toString()
        } catch (e: Exception) {
            o.put("state", "ERROR").put("code", -1).put("durationMs", 0)
                .put("errorCode", e.javaClass.simpleName).put("error", e.message ?: "")
            recordAiCoreTrial(o)
            o.toString()
        }
    }

    private fun aiCoreGenerate(prompt: String): String {
        val o = JSONObject().apply { aiCoreMeta(this) }
        if (prompt.isBlank()) {
            o.put("state", "ERROR").put("code", -1).put("errorCode", "EMPTY_PROMPT").put("text", JSONObject.NULL)
            return o.toString()
        }
        return try {
            val m = aiCoreModel()
            val status = m.checkStatus().get(15, TimeUnit.SECONDS)
            if (status != 3) {
                o.put("state", "UNAVAILABLE").put("code", status).put("errorCode", "NOT_AVAILABLE").put("text", JSONObject.NULL)
                recordAiCoreTrial(o)
                return o.toString()
            }
            val start = System.currentTimeMillis()
            val response = m.generateContent(prompt).get(60, TimeUnit.SECONDS)
            val elapsed = System.currentTimeMillis() - start
            val candidates = response.candidates
            val text = if (candidates.isEmpty()) "" else candidates.first().text
            o.put("state", if (text.isBlank()) "EMPTY" else "OK")
                .put("code", status).put("text", text).put("candidates", candidates.size)
                .put("durationMs", elapsed).put("errorCode", JSONObject.NULL)
            recordAiCoreTrial(o)
            o.toString()
        } catch (e: Exception) {
            o.put("state", "ERROR").put("code", -1).put("text", JSONObject.NULL)
                .put("errorCode", e.javaClass.simpleName).put("error", e.message ?: "")
            recordAiCoreTrial(o)
            o.toString()
        }
    }

    // ---------- OEM / systeme (sans OP15 Toolkit) ----------
    private val speechLock = Any()
    private fun oemSpeak(text: String): String = synchronized(speechLock) {
        // Garde-fou doc 03 : un simple panneau de traduction ouvert ne produit aucun texte traduit,
        // la synthese vocale doit rester silencieuse plutot que lire un message technique.
        val t = text.trim()
        val panelOnly = t.contains("Panneau de traduction OEM ColorOS ouvert", ignoreCase = true) ||
            t.contains("Traduction non extraite", ignoreCase = true) ||
            ("\"translated\":false" in t.replace(" ", "") && ("\"status\":\"panel_open\"" in t.replace(" ", "") || "\"status\":\"timeout\"" in t.replace(" ", "") || "\"status\":\"unavailable\"" in t.replace(" ", "")))
        if (panelOnly || t.isEmpty()) return "Synthese vocale silencieuse : aucune traduction exploitable n'a ete obtenue (panneau OEM seul ou texte vide)."
        speakOne(text)
    }

    private fun speakOne(text: String): String {
        if (text.isBlank()) return "texte vide"
        if (!ttsReady) {
            try { ttsInitLatch.await(4, TimeUnit.SECONDS) } catch (_: Exception) {}
        }
        val engine = tts
        if (engine == null || !ttsReady) return "TTS indisponible sur cet appareil"
        return try {
            val latch = CountDownLatch(1)
            val id = java.util.UUID.randomUUID().toString()
            val outcome = AtomicReference<String?>(null)
            fun finish(key: String?, message: String) {
                if (key == id && outcome.compareAndSet(null, message)) latch.countDown()
            }
            val registered = engine.setOnUtteranceProgressListener(object : UtteranceProgressListener() {
                override fun onStart(utteranceId: String?) {}
                override fun onDone(utteranceId: String?) = finish(utteranceId, "Texte lu a voix haute (TTS natif Hexora).")
                @Deprecated("Deprecated in Java")
                override fun onError(utteranceId: String?) = finish(utteranceId, "Erreur TTS")
                override fun onError(utteranceId: String?, errorCode: Int) = finish(utteranceId, "Erreur TTS $errorCode")
                override fun onStop(utteranceId: String?, interrupted: Boolean) = finish(utteranceId, "Lecture interrompue")
            })
            if (registered != TextToSpeech.SUCCESS) return "Erreur écouteur TTS"
            try {
                if (engine.speak(text, TextToSpeech.QUEUE_FLUSH, null, id) != TextToSpeech.SUCCESS)
                    return "Erreur de lancement TTS"
                // Environ 12 caracteres/s en lecture : un delai fixe de 20 s coupait les textes longs.
                val waitS = (20L + text.length / 8L).coerceAtMost(180L)
                if (!latch.await(waitS, TimeUnit.SECONDS)) {
                    engine.stop()
                    return "Délai TTS dépassé"
                }
                outcome.get() ?: "Erreur TTS"
            } finally {
                engine.setOnUtteranceProgressListener(null)
            }
        } catch (e: Exception) {
            "Erreur TTS : ${e.message}"
        }
    }

    private fun oemThermal(): String {
        val pm = getSystemService(PowerManager::class.java)
        if (pm == null) return "PowerManager indisponible"
        val names = mapOf(
            PowerManager.THERMAL_STATUS_NONE to "Aucun",
            PowerManager.THERMAL_STATUS_LIGHT to "Leger",
            PowerManager.THERMAL_STATUS_MODERATE to "Modere",
            PowerManager.THERMAL_STATUS_SEVERE to "Severe",
            PowerManager.THERMAL_STATUS_CRITICAL to "Critique",
            PowerManager.THERMAL_STATUS_EMERGENCY to "Urgence",
            PowerManager.THERMAL_STATUS_SHUTDOWN to "Arret imminent",
        )
        val status = pm.currentThermalStatus
        val headroom = try { pm.getThermalHeadroom(10) } catch (_: Exception) { Float.NaN }
        return "Statut thermique (PowerManager) : $status (${names[status] ?: "inconnu"})\nPrévision thermique à 10 s : $headroom"
    }

    private fun oemVibrate(ms: Long): String {
        val vib = if (android.os.Build.VERSION.SDK_INT >= 31) {
            getSystemService(VibratorManager::class.java)?.defaultVibrator
        } else {
            @Suppress("DEPRECATION") getSystemService(Vibrator::class.java)
        }
        if (vib == null || !vib.hasVibrator()) return "Vibrateur indisponible"
        val dur = ms.coerceIn(50, 2000)
        return try {
            if (android.os.Build.VERSION.SDK_INT >= 26) vib.vibrate(VibrationEffect.createOneShot(dur, VibrationEffect.DEFAULT_AMPLITUDE))
            else { @Suppress("DEPRECATION") vib.vibrate(dur) }
            "Vibration ${dur} ms."
        } catch (e: Exception) { "Erreur vibration : ${e.message}" }
    }

    private fun oemNotify(title: String, text: String): String {
        if (android.os.Build.VERSION.SDK_INT >= 33 &&
            checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED) {
            return "Permission notifications refusee (POST_NOTIFICATIONS) : autorise Hexora Harness dans les parametres puis relance oem_notify."
        }
        val nm = getSystemService(NotificationManager::class.java) ?: return "NotificationManager indisponible"
        nm.createNotificationChannel(NotificationChannel("hexora_alert", "Hexora Harness", NotificationManager.IMPORTANCE_DEFAULT))
        val n = Notification.Builder(this, "hexora_alert")
            .setSmallIcon(android.R.drawable.stat_notify_chat)
            .setContentTitle(title.ifBlank { "Hexora Harness" })
            .setContentText(text)
            .setAutoCancel(true)
            .build()
        return try {
            nm.notify(1001, n)
            var observed = false
            for (i in 0 until 8) {
                observed = try {
                    nm.activeNotifications?.any { it.id == 1001 && it.packageName == packageName } == true
                } catch (_: Exception) { false }
                if (observed) break
                Thread.sleep(100)
            }
            if (observed) "Notification postee et observee (id 1001) : $title"
            else "Notification demandee (id 1001), presence non confirmee par NotificationManager : $title"
        } catch (e: Exception) { "Erreur notification : ${e.message}" }
    }

    private fun oemOpenApp(pkg: String): String {
        val clean = pkg.trim()
        if (clean.isEmpty()) return "package vide"
        val intent = packageManager.getLaunchIntentForPackage(clean) ?: return "Aucune activite de lancement pour $clean"
        intent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
        return try {
            startActivity(intent)
            var observed = false
            for (i in 0 until 6) {
                Thread.sleep(250)
                if (focusLine().contains(clean, ignoreCase = true)) { observed = true; break }
            }
            if (observed) "Application lancee et observee au premier plan : $clean"
            else "Demande de lancement acceptee pour $clean, premier plan non confirme (etat inconnu)."
        } catch (e: Exception) { "Erreur lancement : ${e.message}" }
    }

    private fun oemGetprop(key: String): String {
        if (key.isBlank()) return "cle vide"
        return try {
            val out = BridgeIO.run(ProcessBuilder("/system/bin/getprop", key), 3000L)
            if (out.isEmpty()) "(propriete vide)" else out
        } catch (e: Exception) { "Erreur getprop : ${e.message}" }
    }

    private fun oemOverlay(enable: Boolean): String {
        if (!enable) {
            stopService(Intent(this, OverlayService::class.java))
            for (i in 0 until 5) {
                if (!OverlayService.active) break
                Thread.sleep(200)
            }
            return if (!OverlayService.active) "Bouton flottant desactive (service arrete)."
            else "Arret du bouton flottant demande, service encore actif (etat non confirme)."
        }
        if (!android.provider.Settings.canDrawOverlays(this)) {
            try {
                val i = Intent(android.provider.Settings.ACTION_MANAGE_OVERLAY_PERMISSION, android.net.Uri.parse("package:$packageName"))
                    .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
                startActivity(i)
            } catch (_: Exception) {}
            return "Permission superposition manquante : autorise Hexora Harness dans l'ecran Parametres qui vient de s'ouvrir, puis relance overlay_toggle."
        }
        return try {
            startForegroundService(Intent(this, OverlayService::class.java))
            var observed = false
            for (i in 0 until 10) {
                Thread.sleep(200)
                if (OverlayService.active) { observed = true; break }
            }
            if (observed) "Bouton flottant actif et observe (orbe Hexora deplacable, clic = ouvrir l'app)."
            else "Demarrage du bouton flottant demande, orbe non observee (etat inconnu)."
        } catch (e: Exception) {
            "Erreur bouton flottant : ${e.message}"
        }
    }

    private fun oemClipboardGet(): String {
        val cm = getSystemService(ClipboardManager::class.java) ?: return "ClipboardManager indisponible"
        val clip = try { cm.primaryClip } catch (e: SecurityException) {
            return "presse-papiers illisible : accès refusé (${e.javaClass.simpleName})"
        } ?: return if (appImportance() <= 100) "(presse-papiers vide)"
            else "presse-papiers illisible : l'application n'a pas le focus (restriction Android 10+)"
        val sb = StringBuilder()
        for (i in 0 until clip.itemCount) {
            val t = try { clip.getItemAt(i).coerceToText(this)?.toString() ?: "" } catch (_: Exception) { "" }
            if (t.isNotEmpty()) { if (sb.isNotEmpty()) sb.append('\n'); sb.append(t) }
        }
        return if (sb.isEmpty()) "(presse-papiers vide)" else sb.toString()
    }

    private fun oemClipboardSet(text: String): String {
        val cm = getSystemService(ClipboardManager::class.java) ?: return "ClipboardManager indisponible"
        return try {
            cm.setPrimaryClip(ClipData.newPlainText("Hexora", text))
            "Presse-papiers mis a jour."
        } catch (e: Exception) {
            "Erreur presse-papiers : ${e.message}"
        }
    }

    // ---------- STT natif (SpeechRecognizer) + boost performance ----------
    private fun cancelListen() {
        listenResult?.set("Écoute annulée")
        listenLatch?.countDown()
        Handler(Looper.getMainLooper()).post {
            activeRecognizer?.let { sr -> runCatching { sr.cancel() } }
        }
    }

    private fun oemListen(timeoutMs: Long, language: String): String {
        if (checkSelfPermission(Manifest.permission.RECORD_AUDIO) != PackageManager.PERMISSION_GRANTED) {
            return "Permission micro refusee (accorde RECORD_AUDIO a Hexora Harness)"
        }
        if (!SpeechRecognizer.isRecognitionAvailable(this)) return "Reconnaissance vocale indisponible sur cet appareil"
        synchronized(speechLock) {
            if (listenActive) return "Une écoute est déjà en cours (utiliser /oem/listen/cancel)"
            listenActive = true
        }
        val latch = CountDownLatch(1)
        val result = AtomicReference("")
        listenLatch = latch
        listenResult = result
        val handler = Handler(Looper.getMainLooper())
        val active = AtomicReference<SpeechRecognizer?>(null)
        val start = Runnable {
            try {
                val sr = SpeechRecognizer.createSpeechRecognizer(this)
                active.set(sr)
                activeRecognizer = sr
                sr.setRecognitionListener(object : RecognitionListener {
                    override fun onReadyForSpeech(params: Bundle?) {}
                    override fun onBeginningOfSpeech() {}
                    override fun onRmsChanged(rmsdB: Float) {}
                    override fun onBufferReceived(buffer: ByteArray?) {}
                    override fun onEndOfSpeech() {}
                    override fun onError(error: Int) {
                        if (result.get().isBlank()) result.set("Erreur reconnaissance vocale (code $error)")
                        latch.countDown()
                    }
                    override fun onResults(results: Bundle?) {
                        val list = results?.getStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION)
                        result.set(list?.firstOrNull()?.trim() ?: "")
                        latch.countDown()
                    }
                    override fun onPartialResults(partialResults: Bundle?) {}
                    override fun onEvent(eventType: Int, params: Bundle?) {}
                })
                val intent = Intent(RecognizerIntent.ACTION_RECOGNIZE_SPEECH)
                    .putExtra(RecognizerIntent.EXTRA_LANGUAGE_MODEL, RecognizerIntent.LANGUAGE_MODEL_FREE_FORM)
                    .putExtra(RecognizerIntent.EXTRA_LANGUAGE, language)
                    .putExtra(RecognizerIntent.EXTRA_MAX_RESULTS, 1)
                sr.startListening(intent)
            } catch (e: Exception) {
                result.set("Erreur STT : ${e.message}")
                latch.countDown()
            }
        }
        if (!handler.post(start)) {
            synchronized(speechLock) { listenActive = false }
            if (listenLatch === latch) { listenLatch = null; listenResult = null }
            return "Service vocal indisponible"
        }
        try {
            latch.await(timeoutMs.coerceIn(2000, 30000), TimeUnit.MILLISECONDS)
        } finally {
            listenActive = false
            if (listenLatch === latch) { listenLatch = null; listenResult = null }
            handler.removeCallbacks(start)
            handler.post {
                active.getAndSet(null)?.let { recognizer ->
                    activeRecognizer = null
                    runCatching { recognizer.cancel() }
                    runCatching { recognizer.destroy() }
                }
            }
        }
        val text = result.get().trim()
        return if (text.isBlank()) "Aucune parole reconnue (timeout ${timeoutMs} ms)" else text
    }

    private fun oemBoost(enable: Boolean): String {
        val flag = if (enable) "true" else "false"
        val out = rootExec("cmd power set-fixed-performance-mode-enabled $flag 2>&1", 6000).trim()
        val failed = out.startsWith("Erreur") || out.contains("timeout", ignoreCase = true) ||
            out.contains("Exception", ignoreCase = true) || out.contains("not found", ignoreCase = true)
        return if (failed) {
            "Échec boost performance (demande $flag non appliquée) : ${out.take(200)}"
        } else {
            "Commande boost performance transmise (demande $flag). Effet non relu par PowerManager (état non vérifié) ; sortie: ${out.ifBlank { "(vide)" }.take(160)}"
        }
    }

    // ---------- AI Unit / traduction OEM (sans OP15 Toolkit) ----------
    private fun aiunitStatus(): String {
        val o = JSONObject()
        o.put("schema", 1).put("time_ms", System.currentTimeMillis())
        val aiunit = try {
            val pi = packageManager.getPackageInfo("com.oplus.aiunit", android.content.pm.PackageManager.GET_PERMISSIONS)
            o.put("aiunitInstalled", true).put("aiunitVersion", pi.versionName ?: JSONObject.NULL)
                .put("aiunitPermissions", pi.requestedPermissions?.size ?: 0)
            true
        } catch (_: Exception) {
            o.put("aiunitInstalled", false).put("aiunitVersion", JSONObject.NULL).put("aiunitPermissions", 0)
            false
        }
        val translate = try {
            val pi = packageManager.getPackageInfo("com.coloros.translate", 0)
            o.put("translateInstalled", true).put("translateVersion", pi.versionName ?: JSONObject.NULL)
            true
        } catch (_: Exception) {
            o.put("translateInstalled", false).put("translateVersion", JSONObject.NULL)
            false
        }
        val resolver = try {
            val i = Intent(Intent.ACTION_PROCESS_TEXT).setType("text/plain").setPackage("com.coloros.translate")
            packageManager.resolveActivity(i, 0) != null
        } catch (_: Exception) { false }
        o.put("processTextResolver", resolver)
        o.put("translationExtractionAvailable", false)
        o.put("directInferenceAvailable", false)
        o.put("note", if (aiunit) "presence du paquet AI Unit verifiee; acces direct a l'inference non demontre (interface constructeur non utilisee)" else "AI Unit absent")
        o.put("translationNote", if (translate && resolver) "panneau OEM ouvrable; aucun texte traduit n'est extrait par le pont" else "traduction OEM indisponible ou non resolue")
        return o.toString()
    }

    // ---------- OCR on-device (ML Kit Text Recognition, sans OP15) ----------
    private fun ocrImage(data: String): String {
        if (data.isBlank()) return "image vide"
        return try {
            val b64 = if (data.contains("base64,")) data.substringAfter("base64,") else data
            val bytes = android.util.Base64.decode(b64, android.util.Base64.DEFAULT)
            val bmp = android.graphics.BitmapFactory.decodeByteArray(bytes, 0, bytes.size) ?: return "image illisible"
            val recognizer = com.google.mlkit.vision.text.TextRecognition.getClient(com.google.mlkit.vision.text.latin.TextRecognizerOptions.DEFAULT_OPTIONS)
            try {
                val input = com.google.mlkit.vision.common.InputImage.fromBitmap(bmp, 0)
                val res = com.google.android.gms.tasks.Tasks.await(recognizer.process(input), 25, TimeUnit.SECONDS)
                val text = res.text.trim()
                if (text.isEmpty()) "(aucun texte reconnu)" else text
            } finally {
                try { recognizer.close() } catch (_: Exception) {}
            }
        } catch (e: Exception) {
            "Erreur OCR : ${e.javaClass.simpleName}: ${e.message}"
        }
    }

    // ---------- root local (su) / fichiers / capture ----------
    private fun rootWrite(path: String, b64: String): String {
        if (path.isBlank()) return "chemin vide"
        if (!path.startsWith("/")) return "chemin absolu requis"
        val clean = b64.replace("\r", "").replace("\n", "").trim()
        if (!Regex("^[A-Za-z0-9+/]*={0,2}$").matches(clean)) return "base64 invalide"
        val bytes = try { android.util.Base64.decode(clean, android.util.Base64.DEFAULT) } catch (_: IllegalArgumentException) { return "base64 invalide" }
        val esc = path.replace("'", "'\\''")
        // Le contenu passe par un fichier prive : un argument de commande est limite a 128 Kio par le noyau
        // ("Argument list too long"), alors que le pont accepte des corps de 1 Mo.
        val src = try { File.createTempFile("rootwrite", ".bin", cacheDir) } catch (e: Exception) { return "Erreur fichier temporaire : ${e.message}" }
        try {
            src.writeBytes(bytes)
            // F4 : suffixe $$ hors guillemets (PID reel), echec explicite non masque.
            val cmd = "T='$esc.tmp.'\$\$; " +
                "if cat '${src.absolutePath}' > \"\$T\" && chmod 644 \"\$T\" && mv -f \"\$T\" '$esc'; " +
                "then ls -l '$esc'; else rm -f \"\$T\"; echo 'Ecriture atomique echouee'; exit 1; fi"
            return rootExec(cmd, 15000)
        } catch (e: java.io.IOException) {
            return "Erreur fichier temporaire : ${e.message}"
        } finally {
            src.delete()
        }
    }

    // ---------- Diagnostic ressources pendant inférence / cycles longs ----------
    private fun procRollup(pid: Int): JSONObject? {
        return try {
            val f = File("/proc/$pid/smaps_rollup")
            if (!f.canRead()) return null
            val o = JSONObject().put("pid", pid)
            f.forEachLine { line ->
                val parts = line.trim().split(Regex("\\s+"))
                if (parts.size >= 2) {
                    val key = parts[0].trimEnd(':').lowercase()
                    val v = parts[1].toLongOrNull() ?: return@forEachLine
                    when (key) {
                        "pss" -> o.put("pss_kb", v)
                        "rss" -> o.put("rss_kb", v)
                        "pss_anon" -> o.put("pss_anon_kb", v)
                        "pss_file" -> o.put("pss_file_kb", v)
                        "pss_shmem" -> o.put("pss_shmem_kb", v)
                        "private_dirty" -> o.put("private_dirty_kb", v)
                        "shared_dirty" -> o.put("shared_dirty_kb", v)
                    }
                }
            }
            o
        } catch (_: Throwable) { null }
    }

    private fun nodeProcesses(): JSONArray {
        val arr = JSONArray()
        try {
            val self = android.os.Process.myPid()
            File("/proc").listFiles()?.forEach { d ->
                if (!d.name.all { it.isDigit() }) return@forEach
                val pid = d.name.toIntOrNull() ?: return@forEach
                val cmd = try { File(d, "cmdline").readText().replace('\u0000', ' ').trim() } catch (_: Throwable) { "" }
                if (cmd.isEmpty() || pid == self) return@forEach
                if (!(cmd.contains("libnode.so") || Regex("(^|/)node(\\.exe)?\\s").containsMatchIn(cmd))) return@forEach
                val r = procRollup(pid) ?: JSONObject().put("pid", pid)
                r.put("cmd", cmd.take(120))
                arr.put(r)
            }
        } catch (_: Throwable) {}
        // Repli root (SELinux peut masquer /proc/<pid>/cmdline aux apps non root) : ps + smaps_rollup.
        if (arr.length() == 0) {
            try {
                val cmd = "ps -A -o PID,NAME,ARGS 2>/dev/null | while read pid name rest; do " +
                    "case \"\$name\" in *libnode*|node|nodejs) " +
                    "echo \"PID \$pid \$name\"; cat /proc/\$pid/smaps_rollup 2>/dev/null | " +
                    "grep -E \"^(Pss|Rss|Pss_Anon|Pss_File|Shared_Dirty|Private_Dirty):\";; esac; done"
                val out = rootExec(cmd, 4000)
                var cur: JSONObject? = null
                out.lines().forEach { line ->
                    val t = line.trim()
                    if (t.startsWith("PID ")) {
                        val parts = t.split(Regex("\\s+"))
                        val pid = parts.getOrNull(1)?.toIntOrNull()
                        val name = parts.getOrNull(2).orEmpty()
                        if (pid != null) {
                            cur = JSONObject().put("pid", pid).put("cmd", name).put("source", "root_fallback")
                            arr.put(cur)
                        }
                    } else if (cur != null && t.contains(":")) {
                        val parts = t.split(Regex("\\s+"))
                        val key = parts[0].trimEnd(':').lowercase()
                        val v = parts.getOrNull(1)?.toLongOrNull() ?: return@forEach
                        when (key) {
                            "pss" -> cur?.put("pss_kb", v)
                            "rss" -> cur?.put("rss_kb", v)
                            "pss_anon" -> cur?.put("pss_anon_kb", v)
                            "pss_file" -> cur?.put("pss_file_kb", v)
                            "shared_dirty" -> cur?.put("shared_dirty_kb", v)
                            "private_dirty" -> cur?.put("private_dirty_kb", v)
                        }
                    }
                }
            } catch (_: Throwable) {}
        }
        return arr
    }

    private fun zramInfo(): JSONObject {
        val o = JSONObject()
        var swapsText = ""
        try {
            swapsText = File("/proc/swaps").readText()
        } catch (_: Throwable) {}
        if (swapsText.isBlank()) {
            try { swapsText = rootExec("cat /proc/swaps 2>/dev/null", 2500) } catch (_: Throwable) {}
        }
        try {
            if (swapsText.isNotBlank()) {
                val lines = swapsText.lines().filter { it.isNotBlank() }
                o.put("swaps", lines.joinToString("\n").take(500))
                val z = lines.firstOrNull { it.contains("zram") }
                if (z != null) {
                    val parts = z.trim().split(Regex("\\s+"))
                    if (parts.size >= 4) {
                        o.put("zram_size_kb", parts[2].toLongOrNull() ?: -1L)
                        o.put("zram_used_kb", parts[3].toLongOrNull() ?: -1L)
                    }
                }
            }
        } catch (_: Throwable) {}
        try {
            val fields = File("/sys/block/zram0/mm_stat").readText().trim().split(Regex("\\s+"))
            if (fields.size >= 3) {
                o.put("zram_orig_bytes", fields[0].toLongOrNull() ?: -1L)
                o.put("zram_compr_bytes", fields[1].toLongOrNull() ?: -1L)
                o.put("zram_mem_used_bytes", fields[2].toLongOrNull() ?: -1L)
            }
        } catch (_: Throwable) {}
        return o
    }

    private fun thermalZones(): JSONArray {
        val arr = JSONArray()
        try {
            val dirs = File("/sys/class/thermal").listFiles { f -> f.name.startsWith("thermal_zone") } ?: return arr
            dirs.sortedBy { it.name }.take(24).forEach { d ->
                try {
                    val type = File(d, "type").readText().trim()
                    val raw = File(d, "temp").readText().trim().toDoubleOrNull() ?: return@forEach
                    val o = JSONObject().put("zone", d.name).put("type", type).put("raw", raw)
                    if (raw > 1000 || raw < -1000) o.put("temp_c", raw / 1000.0) else o.put("temp_c", raw)
                    arr.put(o)
                } catch (_: Throwable) {}
            }
        } catch (_: Throwable) {}
        return arr
    }

    private fun diagSample(): String {
        val o = JSONObject()
        val selfPid = android.os.Process.myPid()
        o.put("time_ms", System.currentTimeMillis())
        o.put("elapsed_realtime_ms", android.os.SystemClock.elapsedRealtime())
        o.put("pid", selfPid)
        o.put("app_pid", selfPid)
        try {
            val mi = android.os.Debug.MemoryInfo()
            android.os.Debug.getMemoryInfo(mi)
            o.put("pss_kb", mi.totalPss)
            try {
                o.put("pss_private_kb", mi.totalPrivateDirty)
                o.put("pss_shared_kb", mi.totalSharedDirty)
            } catch (_: Throwable) {}
        } catch (_: Throwable) { o.put("pss_kb", -1) }
        try {
            val status = File("/proc/self/status").readText()
            fun num(key: String): Long =
                Regex("^$key:\\s+(\\d+)", RegexOption.MULTILINE).find(status)?.groupValues?.get(1)?.toLongOrNull() ?: -1L
            o.put("vm_rss_kb", num("VmRSS"))
            o.put("vm_hwm_kb", num("VmHWM"))
            o.put("rss_anon_kb", num("RssAnon"))
            o.put("rss_file_kb", num("RssFile"))
            o.put("rss_shmem_kb", num("RssShmem"))
            o.put("vm_swap_kb", num("VmSwap"))
            o.put("threads", num("Threads"))
        } catch (_: Throwable) {}
        try { o.put("fds", File("/proc/self/fd").list()?.size ?: -1) } catch (_: Throwable) { o.put("fds", -1) }
        try { procRollup(selfPid)?.let { o.put("smaps_rollup", it) } } catch (_: Throwable) {}
        try { o.put("node_processes", nodeProcesses()) } catch (_: Throwable) { o.put("node_processes", JSONArray()) }
        try { o.put("zram", zramInfo()) } catch (_: Throwable) {}
        try {
            val mem = File("/proc/meminfo").readText()
            fun kb(key: String): Long =
                Regex("^$key:\\s+(\\d+)", RegexOption.MULTILINE).find(mem)?.groupValues?.get(1)?.toLongOrNull() ?: -1L
            o.put("mem_total_kb", kb("MemTotal"))
            o.put("mem_available_kb", kb("MemAvailable"))
            o.put("mem_free_kb", kb("MemFree"))
            o.put("buffers_kb", kb("Buffers"))
            o.put("cached_kb", kb("Cached"))
            o.put("shmem_kb", kb("Shmem"))
            o.put("sreclaimable_kb", kb("SReclaimable"))
            o.put("swap_total_kb", kb("SwapTotal"))
            o.put("swap_free_kb", kb("SwapFree"))
        } catch (_: Throwable) {}
        try {
            val pm = getSystemService(PowerManager::class.java)
            if (pm != null) {
                o.put("thermal_status", pm.currentThermalStatus)
                val hr = try { pm.getThermalHeadroom(10) } catch (_: Exception) { Float.NaN }
                o.put("thermal_headroom_10s", if (hr.isNaN()) JSONObject.NULL else hr.toDouble())
            }
        } catch (_: Throwable) {}
        try { o.put("thermal_zones", thermalZones()) } catch (_: Throwable) {}
        try {
            val b = registerReceiver(null, android.content.IntentFilter(Intent.ACTION_BATTERY_CHANGED))
            if (b != null) {
                o.put("battery_temp_c", b.getIntExtra(android.os.BatteryManager.EXTRA_TEMPERATURE, -1) / 10.0)
                o.put("battery_level", b.getIntExtra(android.os.BatteryManager.EXTRA_LEVEL, -1))
                o.put("battery_status", b.getIntExtra(android.os.BatteryManager.EXTRA_STATUS, -1))
            }
        } catch (_: Throwable) {}
        try {
            val la = File("/proc/loadavg").readText().trim().split(" ").firstOrNull()?.toDoubleOrNull()
            if (la != null) o.put("loadavg_1m", la)
        } catch (_: Throwable) {}
        return o.toString()
    }

    private fun captureScreen(): ByteArray? {
        return try {
            val tmp = File.createTempFile("hexora_cap_", ".png", cacheDir)
            try {
                rootExec("screencap -p ${tmp.absolutePath} && chmod 644 ${tmp.absolutePath}", 8000)
                if (tmp.length() !in 9L..33554432L) return null
                val b = tmp.readBytes()
                if (b.size >= 8 && b.copyOfRange(0, 8).contentEquals(
                        byteArrayOf(-119, 80, 78, 71, 13, 10, 26, 10))) b else null
            } finally {
                if (!tmp.delete()) Log.w(TAG, "Nettoyage capture incomplet")
            }
        } catch (_: Exception) { null }
    }

    // ---------- backend embarque (Node) ----------
    private fun copyAssetDir(assetPath: String, dest: File) {
        val children = assets.list(assetPath) ?: emptyArray()
        if (children.isEmpty()) {
            dest.parentFile?.mkdirs()
            assets.open(assetPath).use { input -> dest.outputStream().use { out -> input.copyTo(out) } }
            return
        }
        dest.mkdirs()
        for (c in children) copyAssetDir(if (assetPath.isEmpty()) c else "$assetPath/$c", File(dest, c))
    }

    private fun httpOk(url: String, headers: Map<String, String> = emptyMap()): Boolean {
        var c: java.net.HttpURLConnection? = null
        return try {
            val conn = java.net.URL(url).openConnection() as java.net.HttpURLConnection
            c = conn
            conn.connectTimeout = 800
            conn.readTimeout = 800
            for ((k, v) in headers) conn.setRequestProperty(k, v)
            conn.responseCode == 200
        } catch (_: Exception) { false }
        finally { try { c?.disconnect() } catch (_: Exception) {} }
    }

    private fun backendHealthy(): Boolean =
        httpOk("http://127.0.0.1:4317/api/health", mapOf("Authorization" to "Bearer $authToken"))

    private fun backendProcessAlive(): Boolean {
        val pid = runCatching {
            File(filesDir, "backend/backend.pid").readText().trim().toIntOrNull()
        }.getOrNull() ?: return false
        return pid > 0 && isBackendPid(pid)
    }

    private fun isBackendPid(pid: Int): Boolean {
        return try {
            val status = File("/proc/$pid/status").readText()
            val uidLine = status.lineSequence().firstOrNull { it.startsWith("Uid:") }
            val uid = uidLine?.split(Regex("\\s+"))?.getOrNull(1)?.toIntOrNull()
            if (uid != android.os.Process.myUid()) return false
            val cmd = String(File("/proc/$pid/cmdline").readBytes(), Charsets.UTF_8).replace('\u0000', ' ')
            cmd.contains("libnode.so") && cmd.contains("server.mjs")
        } catch (_: Exception) { false }
    }

    private fun ensureBackend() {
        synchronized(this) {
            if (backendThread?.isAlive == true) return
            val thread = Thread({
                try {
                    if (!running) return@Thread
                    // Backend Node non-root : lancé comme enfant de l'app (même uid),
                    // libnode.so exécuté depuis nativeLibraryDir, données dans filesDir/backend/data.
                    val runtimeDir = File(filesDir, "backend").apply { mkdirs() }
                    val harnessDir = File(runtimeDir, "harness")
                    val nodelibsDir = File(runtimeDir, "nodelibs")
                    val dataDir = File(runtimeDir, "data").apply { mkdirs() }
                    copyAssetDir("harness", harnessDir)
                    val pkgInfo = packageManager.getPackageInfo(packageName, 0)
                    val libsStamp = "${pkgInfo.versionCode}:${pkgInfo.versionName}:${pkgInfo.lastUpdateTime}"
                    val marker = File(nodelibsDir, ".synced")
                    val synced = runCatching { marker.readText().trim() }.getOrDefault("")
                    if (synced != libsStamp) {
                        copyAssetDir("nodelibs", nodelibsDir)
                        runCatching { marker.writeText(libsStamp) }
                    }
                    // Migration unique des donnees de l'ancien runtime root (/data/local/tmp/hexora-runtime/data).
                    val oldData = File("/data/local/tmp/hexora-runtime/data")
                    try {
                        if (oldData.isDirectory) {
                            oldData.listFiles()?.forEach { f ->
                                if (f.isFile) {
                                    val dst = File(dataDir, f.name)
                                    if (!dst.exists()) runCatching {
                                        f.inputStream().use { i -> dst.outputStream().use { o -> i.copyTo(o) } }
                                    }
                                }
                            }
                        }
                    } catch (e: Exception) { Log.w(TAG, "migration data: ${e.message}") }

                    val nodeBin = File(applicationInfo.nativeLibraryDir, "libnode.so")
                    val server = File(harnessDir, "backend/src/server.mjs")
                    if (!nodeBin.exists() || !server.isFile) {
                        Log.e(TAG, "backend non-root: libnode=${nodeBin.exists()} server=${server.isFile}")
                        return@Thread
                    }
                    // Arret de l'ancien backend root herite (chemin exact), de l'ancien pid non-root, et jeton lisible.
                    val pidFile = File(runtimeDir, "backend.pid")
                    val oldPid = runCatching { pidFile.readText().trim().toIntOrNull() }.getOrNull()
                    runCatching {
                        val killOld = if (oldPid != null && oldPid > 0)
                            "if grep -qa 'libnode.so' /proc/$oldPid/cmdline 2>/dev/null && " +
                            "grep -qa 'server.mjs' /proc/$oldPid/cmdline 2>/dev/null; then kill -9 $oldPid 2>/dev/null; fi; "
                        else ""
                        rootExec("pkill -f \"[h]exora-runtime/harness/backend/src/server.mjs\" 2>/dev/null; " +
                            "pkill -f \"[l]ibnode.so ./server.mjs\" 2>/dev/null; " +
                            killOld +
                            "rm -f /data/local/tmp/hexora-bridge.token 2>/dev/null; true", 6000)
                    }
                    Thread.sleep(400)
                    val logFile = File(runtimeDir, "backend.log")
                    logFile.appendText("--- demarrage non-root ${java.util.Date()} ---\n")
                    val libPath = applicationInfo.nativeLibraryDir + ":" + nodelibsDir.absolutePath
                    val launch = File(runtimeDir, "launch.sh")
                    launch.writeText(buildString {
                        append("#!/system/bin/sh\n")
                        append("echo \$\$ > '${pidFile.absolutePath}'\n")
                        append("exec >> '${logFile.absolutePath}' 2>&1\n")
                        append("echo \"start uid=\$(id -u) ctx=\$(cat /proc/self/attr/current 2>/dev/null)\"\n")
                        val srcDir = runCatching { server.parentFile!!.canonicalPath }.getOrDefault(server.parentFile!!.absolutePath)
                        append("cd '$srcDir' || exit 1\n")
                        append("export LD_LIBRARY_PATH='$libPath'\n")
                        append("export OPENSSL_CONF=/dev/null\n")
                        append("export HEXORA_DEVICE_BRIDGE=1\n")
                        append("export NATIVE_BRIDGE_URL='http://127.0.0.1:$PORT'\n")
                        append("export DATA_DIR='${dataDir.absolutePath}'\n")
                        append("export PORT=4317 HOST=127.0.0.1\n")
                        append("export HOME='${runtimeDir.absolutePath}' TMPDIR='${runtimeDir.absolutePath}'\n")
                        append("export HEXORA_MODELS_DIR='${File(filesDir, "models").absolutePath}'\n")
                        append("export HEXORA_QWEN_KEY_FILE='${File(filesDir, "backend/qwen_api.key").absolutePath}'\n")
                        append("export NATIVE_BRIDGE_TOKEN='$authToken' HARNESS_TOKEN='$authToken'\n")
                        // exec : le PID ecrit dans backend.pid est celui de Node (kill fiable au redemarrage).
                        append("exec '${nodeBin.absolutePath}' './server.mjs'\n")
                        append("echo \"node exit=\$?\"\n")
                    })
                    runCatching { launch.setReadable(true, true); launch.setExecutable(true, true) }
                    // L'app (domaine untrusted_app) ne peut pas execve libnode.so : su passe par magisk,
                    // puis su -d bascule sur l'uid de l'app (Node n'est plus uid 0). Un seul su (pas de
                    // su imbriqué), lancé détaché via setsid depuis un shell fils de l'app.
                    val suPath = listOf("/product/bin/su", "/system/bin/su", "/system/xbin/su", "/sbin/su", "/vendor/bin/su")
                        .firstOrNull { File(it).exists() } ?: "su"
                    val appUid = android.os.Process.myUid()
                    val cmd = "setsid $suPath -d $appUid -c 'exec /system/bin/sh ${launch.absolutePath}' " +
                        "< /dev/null >> '${logFile.absolutePath}' 2>&1 & " +
                        "sleep 1; cat '${pidFile.absolutePath}' 2>/dev/null"
                    val out = BridgeIO.run(ProcessBuilder("/system/bin/sh", "-c", cmd), 8000)
                    var ok = false
                    for (i in 0 until 20) {
                        if (backendHealthy()) { ok = true; break }
                        val alivePid = runCatching { pidFile.readText().trim().toIntOrNull() }.getOrNull()
                        if (alivePid != null && alivePid > 0 && !File("/proc/$alivePid").exists()) break
                        Thread.sleep(250)
                    }
                    if (ok) {
                        val pid = runCatching { pidFile.readText().trim() }.getOrDefault("?")
                        Log.i(TAG, "backend non-root demarre pid=$pid (uid=$appUid) out=${out.trim().take(40)}")
                    } else {
                        val tail = runCatching {
                val raf = java.io.RandomAccessFile(logFile, "r")
                try {
                    val len = minOf(4096L, raf.length())
                    val buf = ByteArray(len.toInt())
                    raf.seek(raf.length() - len)
                    raf.readFully(buf)
                    String(buf, Charsets.UTF_8).replace('\n', ' ').takeLast(500)
                } finally { raf.close() }
            }.getOrDefault("")
                        Log.e(TAG, "backend non-root echec: $tail")
                    }
                } catch (e: Exception) {
                    Log.e(TAG, "backend non-root: ${e.message}")
                }
            }, "hexora-backend-start")
            backendThread = thread
            thread.start()
        }
    }

    // ---------- root local (su) ----------
    private fun rootExec(cmd: String, timeoutMs: Long): String {
        if (cmd.isBlank()) return "commande vide"
        val budget = timeoutMs.coerceAtLeast(1L)
        val deadlineNs = System.nanoTime() + TimeUnit.MILLISECONDS.toNanos(budget)
        // F3 : l'attente du verrou su compte dans le delai de la commande.
        val locked = try { suLock.tryLock(budget, TimeUnit.MILLISECONDS) } catch (e: InterruptedException) {
            Thread.currentThread().interrupt()
            return "Commande interrompue"
        }
        if (!locked) return "Erreur su : verrou occupe (timeout $budget ms)"
        return try {
            val remainingMs = TimeUnit.NANOSECONDS.toMillis(deadlineNs - System.nanoTime())
            if (remainingMs <= 0) return "Erreur su : timeout $budget ms"
            val su = listOf("/product/bin/su", "/system/bin/su", "/system/xbin/su", "/sbin/su", "/vendor/bin/su").firstOrNull { File(it).exists() } ?: "su"
            val escaped = cmd.replace("'", "'\\''")
            BridgeIO.run(ProcessBuilder("/system/bin/sh", "-c", "$su -c '$escaped'"), remainingMs)
        } catch (e: InterruptedException) {
            Thread.currentThread().interrupt()
            "Commande interrompue"
        } catch (e: Exception) {
            "Erreur su : ${e.message}"
        } finally {
            suLock.unlock()
        }
    }
}
