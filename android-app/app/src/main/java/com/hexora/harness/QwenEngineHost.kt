package com.hexora.harness

import android.content.Context
import android.util.Log
import org.json.JSONObject
import java.io.BufferedInputStream
import java.io.DataInputStream
import java.io.EOFException
import java.io.File
import java.io.FileInputStream
import java.io.InputStream
import java.util.concurrent.CountDownLatch
import java.util.concurrent.Executors
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicReference

/**
 * Héberge le moteur d'inférence Qwen4 cloné (MobiInfer) dans le process de notre app.
 *
 * Cycle de vie sérialisé sur un exécuteur dédié (un seul thread natif) :
 * - décision d'état ET publication de la tâche sont faites sous le même verrou (ordre FIFO garanti) ;
 * - stop() planifie la libération (stopLocalApi, unload, shutdown) APRÈS toute tâche en cours ;
 * - en cas d'échec ou d'arrêt demandé pendant le chargement, l'état natif est toujours libéré ;
 * - l'identité GGUF + l'inventaire/plages des experts sont validés avant tout chargement.
 */
object QwenEngineHost {
    private const val TAG = "HexoraQwen"
    private const val MODEL_DIR = "models/qwen4-35b-a3b-q40"
    private const val MEMORY_BUDGET_MB = 12600
    private const val CONTEXT_SIZE = 16384
    private const val LOCAL_API_PORT = 8080
    private const val EXPECTED_LAYERS = 40
    private const val EXPECTED_LAYER_BYTES = 452_984_832L

    private val lock = Any()
    private val executor = Executors.newSingleThreadExecutor { r ->
        Thread(r, "hexora-qwen-native").apply { isDaemon = true }
    }

    @Volatile private var state: String = "idle"
    @Volatile private var detail: String = ""
    @Volatile private var stats: String = ""
    @Volatile private var identity: String = ""
    @Volatile private var started = false
    @Volatile private var stopRequested = false
    @Volatile private var lastCleanupReport: String = ""
    @Volatile private var poisoned = false
    @Volatile private var poisonReason: String = ""
    private var generation = 0
    private var engine: com.mobiinfer.demo.LlamaEngine? = null
    // Singleton natif conservé entre stop/start (comme l'app officielle : unload -> Initialized,
    // puis load sans rappeler init). Le libérer (shutdown) seulement à la fin du processus.
    private var cachedEngine: com.mobiinfer.demo.LlamaEngine? = null
    private var cachedInitDone = false
    @Volatile private var activeR4 = ""
    @Volatile private var verifiedTicket: R4Session.Ticket? = null
    @Volatile private var r4SetupMs = 0L
    private val inheritedPMin = System.getenv("HEXORA_DRAFT_P_MIN")
    private val processInstance = java.util.UUID.randomUUID().toString()
    @Volatile private var hasSuccessfulLoad = false
    private var engineGeneration = -1
    private class StopResult(val latch: CountDownLatch, val report: AtomicReference<String>)
    private var currentStop: StopResult? = null
    @Volatile private var handoffTracePath: String = ""
    // P24 : la vision n'est valide que pour une generation de moteur precise.
    @Volatile private var visionLoadedGeneration: Int = -1
    private class VisionLoad(
        val engine: com.mobiinfer.demo.LlamaEngine,
        val generation: Int,
        val done: CountDownLatch = CountDownLatch(1),
        val result: AtomicReference<String> = AtomicReference("vision non tentee"),
    ) {
        @Volatile var abandoned: Boolean = false
        @Volatile var started: Boolean = false
    }
    private var visionInFlight: VisionLoad? = null
    @Volatile private var localApiKey: String = ""

    /** Cle API locale Qwen (par processus, partagee avec le backend via fichier prive). */
    fun currentLocalApiKey(): String = localApiKey

    /** Vrai si le moteur natif de ce processus est empoisonne (HX40) et doit etre recree. */
    fun isPoisoned(): Boolean = poisoned

    private fun apiKeyFile(context: Context): File =
        File(File(context.filesDir, "backend").apply { mkdirs() }, "qwen_api.key")

    private fun ensureLocalApiKey(context: Context): String {
        val existing = localApiKey
        if (existing.isNotEmpty() && existing.length >= 32) return existing
        val bytes = ByteArray(32)
        java.security.SecureRandom().nextBytes(bytes)
        val key = bytes.joinToString("") { "%02x".format(it) }
        val f = apiKeyFile(context)
        // P36/P37 : ecriture atomique et echec propage (pas d'API sans cle privee valide).
        val tmp = File(f.parentFile, ".${f.name}.${System.nanoTime()}.tmp")
        try {
            tmp.writeText(key)
            tmp.setReadable(true, true)
            tmp.setWritable(true, true)
            if (!tmp.renameTo(f)) throw java.io.IOException("rename ${tmp.name} -> ${f.name} impossible")
            f.setReadable(true, true)
            f.setWritable(true, true)
        } catch (t: Throwable) {
            try { tmp.delete() } catch (_: Throwable) {}
            Log.e(TAG, "ecriture cle API locale: ${t.javaClass.simpleName}: ${t.message}")
            throw IllegalStateException("cle API locale Qwen non ecrite: ${t.message}", t)
        }
        localApiKey = key
        return key
    }

    /** Lecture d'une ligne CRLF/LF sur un flux brut (sans BufferedReader/OkHttp). */
    private fun rawReadLine(inp: InputStream): String? {
        val b = java.io.ByteArrayOutputStream()
        while (true) {
            val c = inp.read()
            if (c < 0) return if (b.size() == 0) null else b.toString("UTF-8")
            if (c == '\n'.code) break
            if (c != '\r'.code) b.write(c)
        }
        return b.toString("UTF-8")
    }

    /**
     * Client HTTP/1.1 minimal sur java.net.Socket vers 127.0.0.1:8080.
     * Evite HttpURLConnection/OkHttp/Okio dans :qwen (watchdog Okio JIT qui
     * crashait en SIGSEGV pendant HX45 shadow rows=2, tombstones 00/01).
     */
    private class RawHttp(val code: Int, val body: String)
    private const val RAW_HTTP_MAX_BODY = 8 * 1024 * 1024

    private fun rawHttp(port: Int, method: String, path: String, body: String = "",
                        headers: Map<String, String> = emptyMap(),
                        connectMs: Int = 3000, readMs: Int = 30000,
                        onFirstByte: (() -> Unit)? = null): RawHttp {
        val sock = java.net.Socket()
        try {
            sock.connect(java.net.InetSocketAddress("127.0.0.1", port), connectMs)
            sock.soTimeout = readMs
            val bytes = body.toByteArray(Charsets.UTF_8)
            val sb = StringBuilder()
            sb.append(method).append(' ').append(path).append(" HTTP/1.1\r\n")
            sb.append("Host: 127.0.0.1:").append(port).append("\r\n")
            sb.append("Connection: close\r\n")
            sb.append("Accept: */*\r\n")
            for ((k, v) in headers) sb.append(k).append(": ").append(v).append("\r\n")
            if (body.isNotEmpty() || method == "POST") {
                sb.append("Content-Length: ").append(bytes.size).append("\r\n")
            }
            sb.append("\r\n")
            val writeWatch = Thread({
                try {
                    Thread.sleep(5000L)
                    try { sock.close() } catch (_: Throwable) {}
                } catch (_: InterruptedException) {}
            }, "rawHttp-write-watch").apply { isDaemon = true; start() }
            try {
                val out = sock.getOutputStream()
                out.write(sb.toString().toByteArray(Charsets.UTF_8))
                if (bytes.isNotEmpty()) out.write(bytes)
                out.flush()
            } finally {
                writeWatch.interrupt()
            }
            val inp = BufferedInputStream(sock.getInputStream())
            val statusLine = rawReadLine(inp) ?: throw java.io.EOFException("reponse HTTP vide")
            val parts = statusLine.split(" ")
            val code = parts.getOrNull(1)?.toIntOrNull() ?: throw java.io.IOException("statut HTTP invalide: $statusLine")
            var chunked = false
            var contentLength = -1
            while (true) {
                val line = rawReadLine(inp) ?: break
                if (line.isEmpty()) break
                val idx = line.indexOf(':')
                if (idx > 0) {
                    val k = line.substring(0, idx).trim().lowercase()
                    val v = line.substring(idx + 1).trim()
                    if (k == "transfer-encoding" && v.lowercase().contains("chunked")) chunked = true
                    if (k == "content-length") contentLength = v.toIntOrNull() ?: -1
                }
            }
            val raw = java.io.ByteArrayOutputStream()
            var firstNotified = false
            fun notifyFirst() {
                if (!firstNotified) { firstNotified = true; onFirstByte?.invoke() }
            }
            fun writeCapped(buf: ByteArray, off: Int, len: Int) {
                if (raw.size() + len > RAW_HTTP_MAX_BODY)
                    throw java.io.IOException("reponse HTTP trop grande (> $RAW_HTTP_MAX_BODY o)")
                raw.write(buf, off, len)
            }
            if (chunked) {
                while (true) {
                    val sizeLine = rawReadLine(inp) ?: throw java.io.EOFException("taille de chunk manquante")
                    val sizeHex = sizeLine.substringBefore(';').trim()
                    val n = sizeHex.toIntOrNull(16) ?: throw java.io.IOException("chunk invalide: $sizeLine")
                    if (n < 0) throw java.io.IOException("chunk negatif")
                    if (n == 0) {
                        // Consommer les trailers jusqu'a la ligne vide.
                        while (true) {
                            val tr = rawReadLine(inp) ?: break
                            if (tr.isEmpty()) break
                        }
                        break
                    }
                    if (n > RAW_HTTP_MAX_BODY - raw.size())
                        throw java.io.IOException("chunk trop grand")
                    val buf = ByteArray(n)
                    var got = 0
                    while (got < n) {
                        val r = inp.read(buf, got, n - got)
                        if (r < 0) throw java.io.EOFException("chunk tronque")
                        if (r > 0) notifyFirst()
                        got += r
                    }
                    raw.write(buf)
                    val crlf = rawReadLine(inp)
                    if (crlf == null || crlf.isNotEmpty())
                        throw java.io.IOException("CRLF de fin de chunk manquant")
                }
            } else if (contentLength >= 0) {
                if (contentLength > RAW_HTTP_MAX_BODY)
                    throw java.io.IOException("Content-Length trop grand: $contentLength")
                val buf = ByteArray(contentLength)
                var got = 0
                while (got < contentLength) {
                    val r = inp.read(buf, got, contentLength - got)
                    if (r < 0) throw java.io.EOFException("corps HTTP tronque ($got/$contentLength)")
                    if (r > 0) notifyFirst()
                    got += r
                }
                raw.write(buf, 0, got)
            } else {
                val buf = ByteArray(4096)
                while (true) {
                    val r = inp.read(buf)
                    if (r < 0) break
                    notifyFirst()
                    writeCapped(buf, 0, r)
                }
            }
            return RawHttp(code, raw.toString("UTF-8"))
        } finally {
            try { sock.close() } catch (_: Throwable) {}
        }
    }

    fun status(): String = buildString {
        val head = if (state.startsWith("prêt")) {
            val live = localApiReady(LOCAL_API_PORT)
            if (live == null) state else "défaillant: API locale non prête ($live)"
        } else state
        append(head)
        if (detail.isNotBlank()) append('\n').append(detail)
        if (identity.isNotBlank()) append('\n').append(identity)
        if (stats.isNotBlank()) append('\n').append(stats)
    }

    /** Interroge /v1/status : null si prêt, sinon motif. */
    private fun localApiReady(port: Int): String? {
        return try {
            val headers = if (localApiKey.isNotEmpty()) mapOf("Authorization" to "Bearer $localApiKey") else emptyMap()
            val r = rawHttp(port, "GET", "/v1/status", "", headers, 1200, 1200)
            if (r.code != 200) return "HTTP ${r.code}"
            val o = JSONObject(r.body)
            if (o.optBoolean("ready", false)) null
            else "worker: ${o.optString("state", "inconnu")}"
        } catch (e: Exception) { "${e.javaClass.simpleName}: ${e.message}" }
    }

    /** Génération de contrôle minimale (SSE, 1 jeton) après démarrage de l'API. */
    private fun warmupGeneration(port: Int): String? {
        val t0 = android.os.SystemClock.elapsedRealtime()
        var phase = "build"
        var events = 0
        fun mark(label: String) {
            phase = label
            Log.i(TAG, "HX34 warmup phase=$phase ms=${android.os.SystemClock.elapsedRealtime()-t0} events=$events")
        }
        return try {
            val body = JSONObject()
                .put("model", "qwen4-les-hexagon.gguf")
                .put("stream", true)
                .put("messages", org.json.JSONArray().put(JSONObject().put("role", "user").put("content", "OK")))
                .put("max_tokens", 1)
                .put("temperature", 0.6)
                .put("chat_template_kwargs", JSONObject().put("enable_thinking", false))
            val headers = mutableMapOf("Content-Type" to "application/json")
            if (localApiKey.isNotEmpty()) headers["Authorization"] = "Bearer $localApiKey"
            mark("write")
            val r = rawHttp(port, "POST", "/v1/chat/completions", body.toString(), headers, 3000, 30000,
                onFirstByte = { mark("first-data") })
            mark("http-${r.code}")
            if (r.code != 200) return "HTTP ${r.code} ${r.body.take(200)}".trim()
            var sawDone = false
            var content = ""
            for (line in r.body.split('\n')) {
                val line2 = line.trimEnd('\r')
                if (!line2.startsWith("data:")) continue
                events++
                if (events == 1) mark("await-content")
                val p = line2.substring(5).trim()
                if (p == "[DONE]") { sawDone = true; mark("done"); break }
                val d = runCatching { JSONObject(p) }.getOrNull() ?: continue
                val ch = d.optJSONArray("choices")?.optJSONObject(0) ?: continue
                val delta = ch.optJSONObject("delta")
                if (delta != null && !delta.isNull("content")) {
                    content += delta.optString("content")
                    if (content.isNotEmpty() && phase != "await-done") mark("await-done")
                }
            }
            if (!sawDone) "flux SSE interrompu sans [DONE]"
            else if (content.isEmpty()) "génération vide"
            else null
        } catch (e: Exception) {
            Log.e(TAG, "HX34 warmup failure phase=$phase ms=${android.os.SystemClock.elapsedRealtime()-t0} events=$events type=${e.javaClass.simpleName}")
            "${e.javaClass.simpleName}: ${e.message}"
        }
    }

    /** Démarre le moteur une seule fois (idempotent), sérialisé avec stop(). */
    fun ensureStarted(context: Context) {
        val app = context.applicationContext
        synchronized(lock) {
            if (poisoned) {
                state = "empoisonne: redemarrage dans ce processus interdit"
                detail = poisonReason
                Log.w(TAG, "POISONED: demarrage refuse ($poisonReason) - relancer l'application")
                return
            }
            if (started) return
            started = true
            stopRequested = false
            generation += 1
            val gen = generation
            state = "démarrage"
            detail = ""
            identity = ""
            stats = ""
            // Publication sous le même verrou que la décision : l'ordre de la file suit l'état.
            executor.execute {
                try {
                    Thread.sleep(1500)
                    if (cancelled(gen)) return@execute
                    // BUG-01 : revalider POISONED au moment effectif du demarrage (pas seulement a l'appel).
                    val blockedByPoison = synchronized(lock) {
                        if (poisoned) {
                            state = "empoisonne: redemarrage dans ce processus interdit"
                            detail = poisonReason
                            started = false
                            true
                        } else false
                    }
                    if (blockedByPoison) return@execute
                    load(app, gen)
                } catch (e: InterruptedException) {
                    Thread.currentThread().interrupt()
                    failStart(gen, "interrompu")
                } catch (t: Throwable) {
                    failStart(gen, "erreur: ${t.javaClass.simpleName}: ${t.message}")
                    Log.e(TAG, "chargement moteur: ${t.message}", t)
                }
            }
        }
    }

    private fun failStart(gen: Int, message: String) {
        synchronized(lock) {
            if (generation == gen) {
                started = false
                if (!stopRequested && !poisoned) state = message
            }
        }
    }

    private fun visionOwnerLocked(w: VisionLoad): Boolean =
        !w.abandoned && !poisoned && !stopRequested &&
            engine === w.engine && engineGeneration == w.generation &&
            engineGeneration >= 0 && hasSuccessfulLoad

    /** Attend que l'API locale ne soit plus occupee (P26) avant de charger le projecteur vision. */
    private fun waitLocalApiIdle(port: Int, timeoutMs: Long, w: VisionLoad): Boolean {
        // P39 : horloge monotone pour les delais.
        val deadlineNs = System.nanoTime() + TimeUnit.MILLISECONDS.toNanos(timeoutMs)
        while (System.nanoTime() < deadlineNs) {
            if (!synchronized(lock) { !poisoned && !stopRequested && engine === w.engine && engineGeneration == w.generation }) {
                return false
            }
            try {
                val headers = if (localApiKey.isNotEmpty()) mapOf("Authorization" to "Bearer $localApiKey") else emptyMap()
                val r = rawHttp(port, "GET", "/v1/status", "", headers, 800, 800)
                if (r.code == 200) {
                    val o = JSONObject(r.body)
                    // P33 : un champ state absent/vide n'est PAS un moteur disponible.
                    val stateStr = o.optString("state", "")
                    if (stateStr == "idle") return true
                }
            } catch (_: Exception) { /* reessayer jusqu'au delai */ }
            try { Thread.sleep(100) } catch (ie: InterruptedException) { Thread.currentThread().interrupt(); return false }
        }
        return false
    }

    /** Appelle la barriere native /v1/internal/vision/prewarm (tache serveur serialisee). */
    private fun nativePrewarmVision(w: VisionLoad): String {
        return try {
            val internal = w.engine.localApiInternalTokenNative()
            if (internal.isNullOrEmpty()) return "echec prewarm vision: token interne absent"
            val headers = mapOf("Content-Type" to "application/json", "Authorization" to "Bearer $internal")
            val r = rawHttp(LOCAL_API_PORT, "POST", "/v1/internal/vision/prewarm", "{}", headers, 3000, 45000)
            val body = r.body
            if (r.code != 200) return "echec prewarm vision HTTP ${r.code} ${body.take(160)}"
            val o = try { JSONObject(body) } catch (_: Exception) { return "echec prewarm vision: reponse non JSON ${body.take(120)}" }
            val status = o.optString("status", "")
            val elapsed = o.optLong("elapsed_ms", 0L)
            return when (status) {
                "loaded" -> "vision chargee en ${elapsed} ms (rc=0)"
                "already_loaded" -> "vision deja chargee"
                else -> {
                    val reason = o.optString("reason", o.optString("error", status.ifEmpty { "inconnu" }))
                    "echec prewarm vision: $status ($reason)"
                }
            }
        } catch (t: Throwable) {
            "echec prewarm vision: ${t.javaClass.simpleName}: ${t.message}"
        }
    }

    private fun runVisionLoad(app: Context, w: VisionLoad) {
        var result = "vision non tentee"
        try {
            // P23/P27 : un seul chargement, et uniquement si le proprietaire/generation est toujours valide.
            val before = synchronized(lock) {
                if (!visionOwnerLocked(w)) {
                    result = "moteur change/arrete avant chargement vision"
                    false
                } else true
            }
            if (before) {
                val mmproj = File(app.filesDir, "$MODEL_DIR/models/mmproj-Qwen4-35B-A3B-Q8_0-pad4320.gguf")
                if (!mmproj.isFile) {
                    result = "mmproj absent: ${mmproj.absolutePath}"
                } else {
                    // Enregistre le chemin mmproj pour le chargement differe serveur (pas encore charge).
                    val regRc = try { w.engine.loadMmproj(mmproj.absolutePath, 4) }
                    catch (t: Throwable) { Log.e(TAG, "enregistrement mmproj: ${t.message}", t); -1 }
                    if (regRc != 0) {
                        result = "echec enregistrement mmproj rc=$regRc ${runCatching { w.engine.lastErrorNative() }.getOrDefault("")}".trim()
                    } else if (!waitLocalApiIdle(LOCAL_API_PORT, 5000, w)) {
                        result = "inference en cours: chargement vision reporte"
                    } else {
                    val stillOwner = synchronized(lock) { visionOwnerLocked(w) }
                    if (!stillOwner) {
                        result = "moteur change/arrete avant chargement vision"
                    } else {
                        w.started = true
                        val t0 = System.nanoTime()
                        // P32 : utiliser la tache native serialisee du serveur (barriere d'admission)
                        // plutot qu'un loadMmproj JNI concurrent des requetes HTTP.
                        val nativeResult = nativePrewarmVision(w)
                        val okNative = nativeResult.startsWith("vision chargee") || nativeResult == "vision deja chargee"
                        if (okNative) {
                            val accepted = synchronized(lock) {
                                if (visionOwnerLocked(w)) {
                                    w.engine.setMinicpmvVersionNative(0)
                                    visionLoadedGeneration = w.generation
                                    true
                                } else false
                            }
                            if (accepted) {
                                val elapsedMs = TimeUnit.NANOSECONDS.toMillis(System.nanoTime() - t0)
                                result = if (nativeResult == "vision deja chargee") "vision deja chargee"
                                else "vision chargee en $elapsedMs ms (rc=0)"
                                Log.i(TAG, result)
                            } else {
                                result = "vision chargee mais moteur change/arrete"
                            }
                        } else {
                            result = nativeResult
                            Log.e(TAG, result)
                        }
                    }
                }
                }
            }
        } catch (t: Throwable) {
            result = "erreur vision: ${t.javaClass.simpleName}: ${t.message}"
        } finally {
            synchronized(lock) {
                w.result.set(result)
                if (visionInFlight === w) visionInFlight = null
            }
            w.done.countDown()
        }
    }

    /** Charge le projecteur vision a la demande (avant une requete image), sur l'executeur unique. */
    fun ensureVision(context: Context): String {
        val app = context.applicationContext
        val w: VisionLoad
        synchronized(lock) {
            if (poisoned) return "empoisonne: chargement vision interdit"
            if (stopRequested) return "moteur en arret: chargement vision refuse"
            val e = engine ?: return "moteur non charge"
            val gen = engineGeneration
            // P38 : le chemin rapide verifie explicitement arret/empoisonnement/generation.
            if (visionLoadedGeneration == gen && gen >= 0 && !stopRequested && !poisoned && engine === e) {
                return "vision deja chargee"
            }
            val existing = visionInFlight
            if (existing != null && existing.engine === e && existing.generation == gen) {
                w = existing
            } else {
                w = VisionLoad(e, gen)
                visionInFlight = w
                executor.execute { runVisionLoad(app, w) }
            }
        }
        return try {
            // P34/P35 : un timeout d'un appelant n'abandonne pas la tache partagee ; si elle
            // termine ensuite, visionLoadedGeneration est mis a jour pour ne pas laisser
            // une allocation native non declaree.
            if (w.done.await(40, TimeUnit.SECONDS)) w.result.get() else "delai chargement vision depasse"
        } catch (ie: InterruptedException) {
            Thread.currentThread().interrupt()
            "interrompu"
        }
    }

    /** Demande l'arrêt ; renvoie le résultat propre à cette demande (latch + rapport). */
    private fun requestStopLocked(): StopResult {
        stopRequested = true
        generation += 1
        val stopGen = generation
        started = false
        if (!poisoned) state = "arrêt demandé"
        val sr = StopResult(CountDownLatch(1), AtomicReference(""))
        currentStop = sr
        // Publication sous le même verrou que la décision (ordre FIFO avec start/cancel).
        executor.execute {
            val e: com.mobiinfer.demo.LlamaEngine? = synchronized(lock) {
                val cur = engine
                // Ne retirer que le moteur qui n'appartient pas à une génération plus récente.
                if (cur != null && engineGeneration <= stopGen) {
                    engine = null
                    engineGeneration = -1
                    cur
                } else null
            }
            val report = if (e != null) cleanupNative(e) else "OK (aucun moteur chargé)"
            sr.report.set(report)
            synchronized(lock) {
                if (!report.startsWith("OK")) {
                    poisoned = true
                    poisonReason = "nettoyage incomplet ($report) - relancer l'application"
                }
                if (generation == stopGen && currentStop === sr) {
                    if (poisoned) {
                        state = "empoisonne: redemarrage dans ce processus interdit"
                        detail = poisonReason
                    } else {
                        state = "arrêté"
                        detail = "nettoyage: $report"
                    }
                    stats = ""
                    verifiedTicket = null
                    activeR4 = ""
                }
                sr.latch.countDown()
            }
        }
        return sr
    }

    fun stop() {
        synchronized(lock) { requestStopLocked() }
    }

    /** Arrêt synchrone optionnel (route /qwen/stop avec wait_ms) : attend et renvoie le bilan des 3 étapes. */
    fun stopAndWait(timeoutMs: Long): String {
        val sr = synchronized(lock) { requestStopLocked() }
        val done = try { sr.latch.await(timeoutMs, TimeUnit.MILLISECONDS) } catch (e: InterruptedException) {
            Thread.currentThread().interrupt(); false
        }
        return if (done) "arrêt terminé : ${sr.report.get()}" else "arrêt en cours (délai ${timeoutMs} ms dépassé)"
    }

    private fun cancelled(gen: Int): Boolean = stopRequested || generation != gen

    private fun cleanupNative(e: com.mobiinfer.demo.LlamaEngine): String {
        val errors = mutableListOf<String>()
        visionLoadedGeneration = -1
        try { e.stopLocalApiNative() } catch (t: Throwable) { errors += "stopLocalApi=${t.javaClass.simpleName}:${t.message}" }
        // Cycle officiel de rechargement : stopLocalApi + unload -> état Initialized ; le backend
        // et l'instance LlamaEngine sont conservés pour un load ultérieur dans le même processus.
        try { e.unload() } catch (t: Throwable) { errors += "unload=${t.javaClass.simpleName}:${t.message}" }
        return if (errors.isEmpty()) "OK (stopLocalApi, unload)" else "ERREURS: ${errors.joinToString("; ")}"
    }

    /** Annule la génération en cours sans arrêter le moteur ; vérifie la génération à l'exécution. */
    fun cancelGeneration() {
        synchronized(lock) {
            val e = engine ?: return
            val gen = engineGeneration
            executor.execute {
                val stillOwner = synchronized(lock) {
                    engine === e && engineGeneration == gen && !stopRequested
                }
                if (stillOwner) try { e.nativeCancelGeneration() } catch (t: Throwable) { Log.w(TAG, "cancel: ${t.message}") }
            }
        }
    }

    /** Relevé structuré actualisé à la demande (sans secret) : stats MoE, perf, télémétrie API. */
    fun telemetry(): String {
        val o = JSONObject()
        val e = synchronized(lock) {
            val ticket = verifiedTicket
            val digest = activeR4
            val live = !stopRequested && !poisoned && engine != null && engineGeneration == generation
            o.put("engine_loaded", engine != null)
            o.put("engine_live", live)
            o.put("process_instance", processInstance)
            o.put("lora_r4_sha256", digest)
            o.put("lora_r4_setup_ms", r4SetupMs)
            o.put("lora_r4_confirmed", live && ticket != null && ticket.digest == digest &&
                runCatching { ticket.verify() }.isSuccess)
            o.put("lora_r4_off", live && digest.isEmpty() && ticket == null &&
                System.getenv("HEXORA_R4_ACK").isNullOrEmpty() && System.getenv("HEXORA_R4_PATH").isNullOrEmpty())
            o.put("vision_loaded", visionLoadedGeneration == engineGeneration && engineGeneration >= 0)
            o.put("generation", generation)
            engine
        }
        if (e == null) return o.toString()
        o.put("moe_stats", runCatching { e.nativeMoeStats() }.getOrNull() ?: JSONObject.NULL)
        o.put("perf_stats", runCatching { e.readPerformanceStatsNative()?.toList() }.getOrNull() ?: JSONObject.NULL)
        o.put("api_telemetry", runCatching { e.getLocalApiTelemetryJsonNative() }.getOrNull() ?: JSONObject.NULL)
        o.put("context_truncated", runCatching { e.wasContextTruncatedNative() }.getOrElse { JSONObject.NULL })
        o.put("low_vmem", runCatching { e.nativeIsLowVmem() }.getOrElse { JSONObject.NULL })
        return o.toString()
    }

    fun resetTelemetry(): String {
        val e = synchronized(lock) { engine } ?: return "moteur non chargé"
        val errs = mutableListOf<String>()
        try { e.resetPerformanceStatsNative() } catch (t: Throwable) { errs += "perf:${t.message}" }
        try { e.resetLocalApiTelemetryNative() } catch (t: Throwable) { errs += "api:${t.message}" }
        return if (errs.isEmpty()) "compteurs réinitialisés" else "erreurs: ${errs.joinToString("; ")}"
    }

    /** Active la trace de routage MoE (JSONL par couche/expert). La sonde TOP8 HX40 est neutralisee
     *  cote natif (split de graphe interdit) et n'est plus annoncee comme active. */
    fun setHandoffTrace(context: Context, enable: Boolean, top8: Boolean = false): String {
        val dir = File(context.filesDir, "trace").apply { mkdirs() }
        val marker = File(dir, ".enabled")
        val topMarker = File(dir, ".top8")
        if (enable) marker.writeText("1") else marker.delete()
        topMarker.delete()
        if (enable) {
            return "trace de routage MoE activee : ecrite au dechargement (redemarrer l'app puis arreter le moteur via /qwen/stop pour vider le fichier) ; sonde HX40 TOP8 indisponible (split de graphe interdit)"
        }
        return "trace de routage MoE desactivee (prochain chargement)"
    }

    private fun configureTop8Trace(context: Context) {
        try {
            File(context.filesDir, "trace").mkdirs()
            File(File(context.filesDir, "trace"), ".top8").delete()
            android.system.Os.unsetenv("HEXORA_TRACE_TOP8")
        } catch (t: Throwable) {
            Log.w(TAG, "top8 trace config: ${t.message}")
        }
    }

    private fun configureHandoffTrace(context: Context) {
        try {
            val dir = File(context.filesDir, "trace").apply { mkdirs() }
            if (!File(dir, ".enabled").isFile) {
                android.system.Os.unsetenv("LLAMA_MOE_HANDOFF_TRACE")
                android.system.Os.unsetenv("LLAMA_MOE_HANDOFF_TRACE_CAPACITY")
                handoffTracePath = ""
                return
            }
            val f = File(dir, "handoff-${System.currentTimeMillis()}.jsonl")
            if (f.exists()) f.delete()
            android.system.Os.setenv("LLAMA_MOE_HANDOFF_TRACE", f.absolutePath, true)
            android.system.Os.setenv("LLAMA_MOE_HANDOFF_TRACE_CAPACITY", "65536", true)
            handoffTracePath = f.absolutePath
            Log.i(TAG, "handoff trace active -> ${f.name}")
        } catch (t: Throwable) {
            Log.w(TAG, "handoff trace config: ${t.message}")
        }
    }

    /** Résumé de la dernière trace de routage MoE : couches 0..39 vues, experts routés, événements. */
    fun handoffTraceSummary(context: Context): String {
        val out = JSONObject()
        try {
            val dir = File(context.filesDir, "trace")
            val f = handoffTracePath.takeIf { it.isNotEmpty() }?.let { File(it) }?.takeIf { it.isFile }
                ?: dir.listFiles()?.filter { it.isFile && it.name.endsWith(".jsonl") }?.maxByOrNull { it.lastModified() }
            if (f == null || !f.isFile) return out.put("trace_present", false).toString()
            out.put("trace_present", true).put("file", f.name).put("bytes", f.length())
            val layers = sortedMapOf<Int, JSONObject>()
            val eventTotals = JSONObject()
            var events = 0
            var layerEvents = 0
            var expertsTotal = 0
            var malformed = 0
            f.bufferedReader(Charsets.UTF_8).use { br ->
                val first = br.readLine()
                if (first != null) {
                    try {
                        val h = JSONObject(first)
                        if (h.has("schema")) {
                            out.put("header", h)
                        } else malformed++
                    } catch (_: Exception) { malformed++ }
                }
                while (true) {
                    val line = br.readLine() ?: break
                    val j = try { JSONObject(line) } catch (_: Exception) { malformed++; continue }
                    events++
                    val ev = j.optString("event")
                    eventTotals.put(ev, eventTotals.optInt(ev) + 1)
                    val layer = j.optInt("layer", -1)
                    if (layer in 0 until EXPECTED_LAYERS) {
                        layerEvents++
                        val li = layers.getOrPut(layer) {
                            JSONObject().put("events", 0).put("experts", org.json.JSONArray())
                        }
                        li.put("events", li.optInt("events") + 1)
                        val expert = j.optInt("expert", -1)
                        if (expert in 0 until 256) {
                            val arr = li.getJSONArray("experts")
                            var seen = false
                            for (k in 0 until arr.length()) if (arr.optInt(k) == expert) { seen = true; break }
                            if (!seen) { arr.put(expert); expertsTotal++ }
                        }
                    }
                }
            }
            val present = layers.keys.toList()
            val perLayer = JSONObject()
            for ((l, info) in layers) {
                val arr = info.getJSONArray("experts")
                val sorted = (0 until arr.length()).map { arr.getInt(it) }.sorted()
                perLayer.put(l.toString(), JSONObject().put("events", info.optInt("events"))
                    .put("experts", org.json.JSONArray(sorted)))
            }
            out.put("events", events).put("layer_events", layerEvents).put("malformed", malformed)
            out.put("event_totals", eventTotals)
            out.put("layers_seen", org.json.JSONArray(present))
            out.put("layers_missing", org.json.JSONArray((0 until EXPECTED_LAYERS).filter { it !in layers }))
            out.put("experts_seen_distinct", expertsTotal)
            out.put("per_layer", perLayer)
        } catch (e: Exception) {
            out.put("error", "${e.javaClass.simpleName}: ${e.message}")
        }
        return out.toString()
    }

    /** Fichier prive optionnel files/debug_env.properties (diagnostic uniquement, prefixes bornes). */
    private fun applyDebugEnvFile(context: Context) {
        try {
            val f = File(context.filesDir, "debug_env.properties")
            if (!f.isFile) return
            f.readLines().forEach { raw ->
                val line = raw.trim()
                if (line.isEmpty() || line.startsWith("#") || !line.contains('=')) return@forEach
                val k = line.substringBefore('=').trim()
                if (k.startsWith("HEXORA_R4_")) return@forEach
                val v = line.substringAfter('=').trim()
                if (!Regex("^(GGML_HEXAGON_|LLAMA_MOE_|HEXORA_|MOBIINFER_)[A-Z0-9_]+$").matches(k)) return@forEach
                try {
                    android.system.Os.setenv(k, v, true)
                    Log.i(TAG, "debug env $k=$v")
                } catch (t: Throwable) {
                    Log.e(TAG, "debug env $k echec: ${t.message}")
                }
            }
        } catch (t: Throwable) {
            Log.w(TAG, "debug env file: ${t.message}")
        }
    }

    private fun load(context: Context, gen: Int) {
        synchronized(lock) {
            if (poisoned) {
                state = "empoisonne: redemarrage dans ce processus interdit"
                detail = poisonReason
                started = false
                return
            }
        }
        val root = File(context.filesDir, MODEL_DIR)
        val model = File(root, "models/qwen4-les-hexagon.gguf")
        val experts = File(root, "experts-htp-tiled")
        // Comme l'app officielle : cacheDir racine pour que nativeSetCacheDir en deduise
        // <parent>/files = filesDir (config trace, q4-ops, etc.).
        val cacheDir = context.cacheDir.apply { mkdirs() }
        val check = validateModel(model, experts)
        if (check.startsWith("ERREUR")) {
            synchronized(lock) {
                if (generation == gen) {
                    started = false
                    if (!stopRequested) state = "modèle invalide: $check"
                }
            }
            Log.e(TAG, "validation modèle: $check")
            return
        }
        identity = check
        if (cancelled(gen)) return

        android.system.Os.unsetenv("HEXORA_OPENCL")
        android.system.Os.unsetenv("HEXORA_HX39_NO_LOOKAHEAD")
        android.system.Os.unsetenv("HEXORA_HX45")
        // Removing the debug file must not retain an earlier override after a reload.
        if (inheritedPMin.isNullOrEmpty()) android.system.Os.unsetenv("HEXORA_DRAFT_P_MIN")
        else android.system.Os.setenv("HEXORA_DRAFT_P_MIN", inheritedPMin, true)
        applyDebugEnvFile(context)
        var e: com.mobiinfer.demo.LlamaEngine? = null
        var success = false
        // BUG-04 : seul un chargement COMPLET (generation de controle OK) rend un reload ulterieur
        // "chaud" ; une simple init backend ne suffit pas.
        val reloadAttempt = hasSuccessfulLoad
        try {
            activeR4 = ""
            state = "vérification LoRA R4"
            verifiedTicket = null
            val setupStart = android.os.SystemClock.elapsedRealtime()
            val r4 = R4Session.configure(context, model, experts, reloadAttempt) { cancelled(gen) }
            r4SetupMs = android.os.SystemClock.elapsedRealtime() - setupStart
            if (cancelled(gen)) return
            state = "chargement bibliothèques"
            val nativeDir = context.applicationInfo.nativeLibraryDir
            val firstInit = cachedEngine == null || !cachedInitDone
            val eng = cachedEngine ?: com.mobiinfer.demo.LlamaEngine().also { cachedEngine = it }
            e = eng
            synchronized(lock) {
                engine = eng
                engineGeneration = gen
                visionLoadedGeneration = -1
                visionInFlight?.abandoned = true
                visionInFlight = null
            }

            configureHandoffTrace(context)
            configureTop8Trace(context)
            if (firstInit) {
                state = "init backend"
                val probe = File(context.noBackupFilesDir, "qwen_htp_probe").absolutePath
                eng.init(nativeDir, true, probe)
                cachedInitDone = true
                if (cancelled(gen)) return
            } else {
                state = "réutilisation backend initialisé"
            }
            try { eng.nativeSetCacheDir(cacheDir.absolutePath) } catch (_: Throwable) {}
            val backend = runCatching { eng.nativeGetActiveBackend() }.getOrDefault("?")
            val desc = runCatching { eng.nativeGetBackendDescription() }.getOrDefault("?")
            val sysInfo = runCatching { eng.systemInfo() }.getOrDefault("")
            detail = "backend=$backend desc=$desc\n${sysInfo.take(1200)}"
            Log.i(TAG, "backend=$backend desc=$desc firstInit=$firstInit")

            eng.setImageTokenLimitsNative(64, 1024)
            eng.setElasticResizeEnabledNative(true)
            eng.setEnableThinkingNative(false)
            eng.setSamplingTemperatureNative(0.6f)
            eng.setDmaPaceModeNative(0)
            try { eng.setResidualProjectionNative("", 0.0f) } catch (_: Throwable) {}

            state = "chargement modèle"
            // HEXORA_NO_DRAFT=1 permet de desactiver le draft/speculatif (experimental ;
            // le chemin sans draft du runtime peut bloquer le prefill, donc desactive par defaut).
            val noDraft = System.getenv("HEXORA_NO_DRAFT") ?: "0"
            // Ne pas imposer 0.90 par defaut : laisser le seuil natif MobiInfer (0.30 Q4_0 cache <=140,
            // 0.20 <=64, adaptatif) ; surcharge possible via HEXORA_DRAFT_P_MIN.
            val draftPMin = System.getenv("HEXORA_DRAFT_P_MIN")?.trim()
            try {
                android.system.Os.setenv("HEXORA_NO_DRAFT", noDraft, true)
                if (!draftPMin.isNullOrEmpty()) android.system.Os.setenv("HEXORA_DRAFT_P_MIN", draftPMin, true) else android.system.Os.unsetenv("HEXORA_DRAFT_P_MIN")
            } catch (t: Throwable) {
                // P28 : ne jamais ignorer silencieusement un echec de configuration native.
                Log.e(TAG, "Os.setenv configuration draft: ${t.javaClass.simpleName}: ${t.message}")
                detail = "avertissement config env: ${t.message}"
            }
            val t0 = System.currentTimeMillis()
            val rc = eng.load(model.absolutePath, experts.absolutePath, MEMORY_BUDGET_MB, CONTEXT_SIZE)
            if (rc != 0) {
                state = "échec load rc=$rc: ${runCatching { eng.lastErrorNative() }.getOrDefault("")}"
                Log.e(TAG, state)
                return
            }
            Log.i(TAG, "load OK en ${System.currentTimeMillis() - t0} ms")
            if (cancelled(gen)) return

            // Projecteur vision charge paresseusement (POST /qwen/vision/ensure) : on enregistre
            // seulement le chemin avant prepare() (le runtime MoE le differe), sans charger les
            // 467 Mo au demarrage.
            synchronized(lock) { visionLoadedGeneration = -1 }
            val mmproj = File(root, "models/mmproj-Qwen4-35B-A3B-Q8_0-pad4320.gguf")
            if (mmproj.isFile) {
                val regRc = try { eng.loadMmproj(mmproj.absolutePath, 4) }
                catch (t: Throwable) { Log.e(TAG, "enregistrement mmproj: ${t.message}", t); -1 }
                Log.i(TAG, "enregistrement mmproj (differe) rc=$regRc")
                if (regRc == 0) { try { eng.setMinicpmvVersionNative(0) } catch (_: Throwable) {} }
            } else {
                Log.w(TAG, "mmproj absent: ${mmproj.absolutePath}")
            }
            if (cancelled(gen)) return

            state = "préparation"
            val t1 = System.currentTimeMillis()
            val prc = eng.prepare()
            if (prc != 0) {
                state = "échec prepare rc=$prc: ${runCatching { eng.lastErrorNative() }.getOrDefault("")}"
                Log.e(TAG, state)
                return
            }
            Log.i(TAG, "prepare OK en ${System.currentTimeMillis() - t1} ms")
            if (cancelled(gen)) return

            r4?.verify()
            state = "démarrage API locale"
            // API locale protegee par une cle par processus (pas d'acces anonyme sur loopback).
            val apiKey = ensureLocalApiKey(context)
            val port = eng.startLocalApiWithHostNative("127.0.0.1", LOCAL_API_PORT, apiKey)
            if (port > 0 && !cancelled(gen)) {
                val apiPort = runCatching { eng.localApiPortNative() }.getOrDefault(-1)
                val bindHost = runCatching { eng.localApiBindHostNative() }.getOrDefault("?")
                val keyConfigured = runCatching { !eng.localApiInternalTokenNative().isNullOrEmpty() }.getOrDefault(false)
                val moe = runCatching { eng.nativeMoeStats() }.getOrDefault("").take(900)
                val lowVmem = runCatching { eng.nativeIsLowVmem() }.getOrDefault(false)
                stats = "api_port=$port api_port_natif=$apiPort api_bind=$bindHost api_cle_interne=$keyConfigured " +
                    "low_vmem=$lowVmem\nstats=$moe"
                val statusErr = if (port != LOCAL_API_PORT || apiPort != port || bindHost != "127.0.0.1")
                    "incohérence port/hôte (retour=$port natif=$apiPort bind=$bindHost)" else localApiReady(port)
                if (cancelled(gen)) return
                if (statusErr != null) {
                    state = "échec vérification API: $statusErr"
                    Log.e(TAG, state)
                } else {
                    state = "vérification génération de contrôle"
                    val warmErr = warmupGeneration(port)
                    if (cancelled(gen)) return
                    if (warmErr != null) {
                        state = "échec génération de contrôle: $warmErr"
                        Log.e(TAG, state)
                    } else {
                        r4?.verify()
                        verifiedTicket = r4
                        activeR4 = r4?.digest.orEmpty()
                        if (r4 != null) stats += "\nlora_r4_sha256=" + r4.digest
                        success = true
                        hasSuccessfulLoad = true
                        state = "prêt (port $port, génération de contrôle OK)"
                        Log.i(TAG, "Qwen4 prêt sur http://127.0.0.1:$port/v1")
                    }
                }
            } else {
                val err = runCatching { eng.lastErrorNative() }.getOrDefault("")
                state = "échec API locale rc=$port $err".trim()
                Log.e(TAG, state)
            }
        } catch (t: Throwable) {
            state = "erreur: ${t.javaClass.simpleName}: ${t.message}"
            Log.e(TAG, "chargement moteur: ${t.message}", t)
        } finally {
            if (!success) {
                val cur = e ?: engine
                val cleanup = if (cur != null) cleanupNative(cur) else ""
                // BUG-03 : une annulation volontaire (stop/remplacement de generation) n'est pas
                // un echec fatal et ne doit pas empoisonner le moteur si le nettoyage reussit.
                val intentionalCancel = stopRequested || generation != gen
                synchronized(lock) {
                    if (engine === cur) {
                        engine = null
                        engineGeneration = -1
                    }
                    if (generation == gen) {
                        started = false
                        if (!poisoned && state.startsWith("prêt")) state = "arrêté"
                    }
                    if ((reloadAttempt && !intentionalCancel) || cleanup.startsWith("ERREURS")) {
                        poisoned = true
                        poisonReason = if (reloadAttempt && !intentionalCancel)
                            "reload same-process echoue ($state ; nettoyage=$cleanup) - relancer l'application"
                        else "nettoyage incomplet ($cleanup) - relancer l'application"
                        state = "empoisonne: redemarrage dans ce processus interdit"
                        detail = poisonReason
                        Log.e(TAG, "POISONED: $poisonReason")
                    } else if (intentionalCancel && state.startsWith("prêt")) {
                        state = "arrêté"
                    }
                }
            }
        }
    }

    // ---------- Validation identité GGUF + inventaire/plages experts ----------

    private fun validateModel(model: File, experts: File): String {
        if (!model.isFile || model.length() < 1024L * 1024L) {
            return "ERREUR modèle absent ou vide: ${model.absolutePath}"
        }
        if (!experts.isDirectory) return "ERREUR dossier experts absent: ${experts.absolutePath}"
        val missing = (0 until EXPECTED_LAYERS).map { File(experts, "layer_%03d.bin".format(it)) }
            .filter { !it.isFile || it.length() != EXPECTED_LAYER_BYTES }
        if (missing.isNotEmpty()) {
            return "ERREUR experts: ${missing.size}/$EXPECTED_LAYERS fichiers absents ou taille != $EXPECTED_LAYER_BYTES"
        }
        val manifest = File(experts, "manifest.json")
        if (!manifest.isFile) return "ERREUR manifest.json des experts absent"
        val expertInfo = try {
            val m = JSONObject(manifest.readText())
            val mo = m.optJSONObject("model")
            val arch = mo?.optString("arch").orEmpty()
            val count = mo?.optInt("expert_count", -1) ?: -1
            val used = mo?.optInt("expert_used_count", -1) ?: -1
            if (arch != "qwen4exp" || count != 256 || used != 8) {
                return "ERREUR manifest experts inattendu: arch=$arch experts=$count top=$used"
            }
            val entries = m.optJSONArray("entries") ?: return "ERREUR manifest experts: entries absent"
            val layers = mutableSetOf<Int>()
            val families = mutableMapOf<Int, MutableSet<String>>()
            // Disposition layer_major_expert : chaque famille est entrelacée par expert (stride).
            data class Tile(val fam: String, val off: Long, val len: Long, val stride: Long, val file: String)
            val tilesByLayer = mutableMapOf<Int, MutableList<Tile>>()
            for (i in 0 until entries.length()) {
                val e = entries.getJSONObject(i)
                val layer = e.optInt("layer", -1)
                if (layer !in 0 until EXPECTED_LAYERS) return "ERREUR manifest experts: couche invalide $layer"
                val fam = e.optString("tensor_family")
                val rf = e.optString("repacked_file")
                val off = e.optLong("repacked_offset", -1)
                val len = e.optLong("exact_byte_length", -1)
                val stride = e.optLong("expert_stride", -1)
                if (fam.isBlank() || rf.isBlank() || off < 0 || len <= 0 || stride <= 0) return "ERREUR manifest experts: entrée $i incomplète"
                if (rf != "layer_%03d.bin".format(layer)) return "ERREUR manifest experts: fichier $rf inattendu pour couche $layer"
                val f = File(experts, rf)
                if (!f.isFile || f.length() != EXPECTED_LAYER_BYTES) return "ERREUR tuile experts taille: $rf"
                if (len % count != 0L) return "ERREUR manifest experts: exact_byte_length non divisible par $count"
                layers.add(layer)
                families.getOrPut(layer) { mutableSetOf() }.add(fam)
                tilesByLayer.getOrPut(layer) { mutableListOf() }.add(Tile(fam, off, len, stride, rf))
            }
            if (layers.size != EXPECTED_LAYERS) return "ERREUR manifest experts: ${layers.size}/$EXPECTED_LAYERS couches"
            for (layer in 0 until EXPECTED_LAYERS) {
                val ts = tilesByLayer[layer]?.sortedBy { it.off } ?: return "ERREUR tuiles couche $layer absentes"
                if (ts.size != 3 || families[layer]?.size != 3) return "ERREUR familles couche $layer (${ts.size} tuiles)"
                val stride = ts[0].stride
                if (ts.any { it.stride != stride }) return "ERREUR stride incohérent couche $layer"
                if (count.toLong() * stride != EXPECTED_LAYER_BYTES) return "ERREUR experts*stride couche $layer"
                var expectedOff = 0L
                for (t in ts) {
                    if (t.off != expectedOff) return "ERREUR plage couche $layer: offset ${t.off} != $expectedOff"
                    val familyBytes = t.len / count
                    if (familyBytes <= 0 || expectedOff + familyBytes > stride) return "ERREUR plage couche $layer: famille hors stride"
                    expectedOff += familyBytes
                }
                if (expectedOff != stride) return "ERREUR plage couche $layer: somme familles $expectedOff != stride $stride"
            }
            "experts=arch:$arch layers=${layers.size} tensors=${entries.length()} experts:$count top:$used tailles/plages:ok"
        } catch (e: Exception) {
            "ERREUR lecture manifest experts: ${e.message}"
        }
        if (expertInfo.startsWith("ERREUR")) return expertInfo
        val gguf = try { parseGgufHeader(model) } catch (e: Exception) { "ERREUR GGUF illisible (${e.message})" }
        if (gguf.startsWith("ERREUR")) return gguf
        return "modele=${model.name} taille=${model.length()} $gguf\n$expertInfo"
    }

    private fun readLE(i: InputStream, size: Int): Long {
        val b = ByteArray(size)
        DataInputStream(i).readFully(b)
        var v = 0L
        for (k in 0 until size) v = v or ((b[k].toLong() and 0xff) shl (8 * k))
        return v
    }

    private fun readU32(i: InputStream): Long = readLE(i, 4)
    private fun readU64(i: InputStream): Long = readLE(i, 8)

    private fun readStr(i: InputStream): String {
        val n = readU64(i)
        if (n < 0 || n > 8L * 1024 * 1024) throw EOFException("chaîne GGUF trop longue")
        val b = ByteArray(n.toInt())
        DataInputStream(i).readFully(b)
        return String(b, Charsets.UTF_8)
    }

    private fun skipFully(i: InputStream, count: Long) {
        var left = count
        val buf = ByteArray(8192)
        while (left > 0) {
            val n = i.read(buf, 0, minOf(left, buf.size.toLong()).toInt())
            if (n < 0) throw EOFException("fin GGUF")
            left -= n
        }
    }

    private fun skipGgufValue(i: InputStream, type: Int, depth: Int) {
        if (depth > 8) throw EOFException("profondeur GGUF")
        when (type) {
            0, 1, 7 -> skipFully(i, 1)
            2, 3 -> skipFully(i, 2)
            4, 5, 6 -> skipFully(i, 4)
            8 -> { val n = readU64(i); if (n < 0) throw EOFException(); skipFully(i, n) }
            9 -> {
                val et = readU32(i).toInt()
                val n = readU64(i)
                if (n < 0 || n > 50_000_000L) throw EOFException("tableau GGUF")
                for (k in 0 until n) skipGgufValue(i, et, depth + 1)
            }
            10, 11, 12 -> skipFully(i, 8)
            else -> throw EOFException("type GGUF $type")
        }
    }

    private fun readScalar(i: InputStream, type: Int): String? = when (type) {
        0 -> readLE(i, 1).toString()
        1 -> readLE(i, 1).toByte().toString()
        2 -> readLE(i, 2).toString()
        3 -> readLE(i, 2).toShort().toString()
        4 -> readLE(i, 4).toString()
        5 -> readLE(i, 4).toInt().toString()
        6 -> java.lang.Float.intBitsToFloat(readLE(i, 4).toInt()).toString()
        7 -> (readLE(i, 1) != 0L).toString()
        8 -> readStr(i)
        10 -> java.lang.Long.toUnsignedString(readLE(i, 8))
        11 -> readLE(i, 8).toString()
        12 -> java.lang.Double.longBitsToDouble(readLE(i, 8)).toString()
        else -> null
    }

    private fun parseGgufHeader(file: File): String {
        BufferedInputStream(FileInputStream(file)).use { raw ->
            val magic = ByteArray(4)
            DataInputStream(raw).readFully(magic)
            if (String(magic, Charsets.US_ASCII) != "GGUF") return "ERREUR GGUF: signature invalide"
            val version = readU32(raw)
            if (version < 2L || version > 3L) return "ERREUR GGUF: version $version non supportee"
            val tensors = readU64(raw)
            val kvCount = readU64(raw)
            if (tensors <= 0 || kvCount <= 0 || kvCount > 100000) return "ERREUR GGUF: en-tete invalide (tensors=$tensors kv=$kvCount)"
            val wanted = mapOf(
                "general.architecture" to "arch",
                "general.name" to "nom",
                "general.file_type" to "file_type",
                "general.quantization_version" to "quant_version",
                ".block_count" to "block_count",
                ".expert_count" to "expert_count",
                ".expert_used_count" to "expert_used_count",
                ".embedding_length" to "embedding_length",
                ".context_length" to "context_length",
            )
            val found = linkedMapOf<String, String>()
            for (k in 0 until kvCount) {
                val key = readStr(raw)
                val type = readU32(raw).toInt()
                val label = wanted.entries.firstOrNull { key == it.key || (it.key.startsWith(".") && key.endsWith(it.key)) }?.value
                if (label != null && found[label] == null && type != 9) {
                    val v = readScalar(raw, type)
                    if (v != null) found[label] = v
                } else {
                    skipGgufValue(raw, type, 0)
                }
            }
            if (found["arch"] != "qwen4exp") return "ERREUR GGUF: architecture ${found["arch"]} != qwen4exp"
            if (found["block_count"] != "40") return "ERREUR GGUF: block_count ${found["block_count"]} != 40"
            if (found["expert_count"] != "256" || found["expert_used_count"] != "8") {
                return "ERREUR GGUF: experts ${found["expert_count"]}/${found["expert_used_count"]} != 256/8"
            }
            val sb = StringBuilder("gguf=v$version tensors=$tensors kv=$kvCount")
            for ((k, v) in found) sb.append(' ').append(k).append('=').append(v.take(80))
            return sb.toString()
        }
    }
}
