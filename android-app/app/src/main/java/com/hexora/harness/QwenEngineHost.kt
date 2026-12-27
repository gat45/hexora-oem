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
import java.util.concurrent.Executors

/**
 * Héberge le moteur d'inférence Qwen4 cloné (MobiInfer) dans le process de notre app.
 *
 * Cycle de vie sérialisé sur un exécuteur dédié (un seul thread natif) :
 * - ensureStarted() planifie le chargement (init, load, mmproj, prepare, API 8080) ;
 * - stop() planifie la libération (cancel, stopLocalApi, unload, shutdown) APRÈS toute tâche en cours ;
 * - en cas d'échec ou d'arrêt demandé pendant le chargement, l'état natif est toujours libéré ;
 * - l'identité GGUF + l'inventaire des experts sont validés avant tout chargement.
 */
object QwenEngineHost {
    private const val TAG = "HexoraQwen"
    private const val MODEL_DIR = "models/qwen4-35b-a3b-q40"
    // Budget effectif élastique calculé par MobiInfer sur ce 16 Go : (15846-3169) arrondi = 12600 Mo.
    private const val MEMORY_BUDGET_MB = 12600
    private const val CONTEXT_SIZE = 16384
    private const val LOCAL_API_PORT = 8080
    private const val EXPECTED_LAYERS = 40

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
    private var generation = 0
    private var engine: com.mobiinfer.demo.LlamaEngine? = null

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
            val c = java.net.URL("http://127.0.0.1:$port/v1/status").openConnection() as java.net.HttpURLConnection
            c.connectTimeout = 1200
            c.readTimeout = 1200
            try {
                if (c.responseCode != 200) return "HTTP ${c.responseCode}"
                val body = c.inputStream.bufferedReader(Charsets.UTF_8).use { it.readText() }
                val o = JSONObject(body)
                if (o.optBoolean("ready", false)) null
                else "worker: ${o.optString("state", "inconnu")}"
            } finally { c.disconnect() }
        } catch (e: Exception) { "${e.javaClass.simpleName}: ${e.message}" }
    }

    /** Génération de contrôle minimale (SSE, 1 jeton) après démarrage de l'API. */
    private fun warmupGeneration(port: Int): String? {
        var conn: java.net.HttpURLConnection? = null
        return try {
            val body = JSONObject()
                .put("model", "qwen4-les-hexagon.gguf")
                .put("stream", true)
                .put("messages", org.json.JSONArray().put(JSONObject().put("role", "user").put("content", "OK")))
                .put("max_tokens", 1)
                .put("temperature", 0.6)
                .put("chat_template_kwargs", JSONObject().put("enable_thinking", false))
            val c = java.net.URL("http://127.0.0.1:$port/v1/chat/completions").openConnection() as java.net.HttpURLConnection
            conn = c
            c.requestMethod = "POST"
            c.doOutput = true
            c.connectTimeout = 3000
            c.readTimeout = 15000
            c.setRequestProperty("Content-Type", "application/json")
            c.outputStream.use { it.write(body.toString().toByteArray(Charsets.UTF_8)) }
            val code = c.responseCode
            if (code != 200) {
                val err = runCatching { c.errorStream?.bufferedReader()?.use { r -> r.readText().take(200) } ?: "" }.getOrDefault("")
                return "HTTP $code $err".trim()
            }
            var sawDone = false
            var content = ""
            c.inputStream.bufferedReader(Charsets.UTF_8).use { br ->
                while (true) {
                    val line = br.readLine() ?: break
                    if (!line.startsWith("data:")) continue
                    val p = line.substring(5).trim()
                    if (p == "[DONE]") { sawDone = true; break }
                    val d = runCatching { JSONObject(p) }.getOrNull() ?: continue
                    val ch = d.optJSONArray("choices")?.optJSONObject(0) ?: continue
                    val delta = ch.optJSONObject("delta")
                    if (delta != null && !delta.isNull("content")) content += delta.optString("content")
                }
            }
            if (!sawDone) "flux SSE interrompu sans [DONE]"
            else if (content.isEmpty()) "génération vide"
            else null
        } catch (e: Exception) {
            "${e.javaClass.simpleName}: ${e.message}"
        } finally {
            try { conn?.disconnect() } catch (_: Exception) {}
        }
    }

    /** Démarre le moteur une seule fois (idempotent), sérialisé avec stop(). */
    fun ensureStarted(context: Context) {
        val app = context.applicationContext
        val gen: Int
        synchronized(lock) {
            if (started) return
            started = true
            stopRequested = false
            generation += 1
            gen = generation
            state = "démarrage"
            detail = ""
            identity = ""
            stats = ""
        }
        executor.execute {
            try {
                Thread.sleep(1500)
                if (cancelled(gen)) return@execute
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

    private fun failStart(gen: Int, message: String) {
        synchronized(lock) {
            if (generation == gen) {
                started = false
                if (!stopRequested) state = message
            }
        }
    }

    /** Demande l'arrêt ; la libération native s'exécute après la tâche en cours sur le même thread. */
    fun stop() {
        val stopGen: Int
        synchronized(lock) {
            stopRequested = true
            generation += 1
            stopGen = generation
            started = false
        }
        executor.execute {
            val e = engine
            engine = null
            if (e != null) cleanupNative(e)
            synchronized(lock) {
                // Ne pas écraser l'état d'un nouveau démarrage déjà planifié.
                if (generation == stopGen) {
                    state = "arrêté"
                    detail = ""
                    stats = ""
                }
            }
        }
    }

    private fun cancelled(gen: Int): Boolean = stopRequested || generation != gen

    private fun cleanupNative(e: com.mobiinfer.demo.LlamaEngine) {
        try { e.stopLocalApiNative() } catch (_: Throwable) {}
        try { e.unload() } catch (_: Throwable) {}
        try { e.shutdown() } catch (_: Throwable) {}
    }

    /** Annule la génération en cours sans arrêter le moteur (route /qwen/cancel). */
    fun cancelGeneration() {
        val e = synchronized(lock) { engine }
        if (e != null) executor.execute {
            try { e.nativeCancelGeneration() } catch (_: Throwable) {}
        }
    }

    private fun load(context: Context, gen: Int) {
        val root = File(context.filesDir, MODEL_DIR)
        val model = File(root, "models/qwen4-les-hexagon.gguf")
        val experts = File(root, "experts-htp-tiled")
        val cacheDir = File(context.cacheDir, "qwen4").apply { mkdirs() }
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

        var e: com.mobiinfer.demo.LlamaEngine? = null
        var success = false
        try {
            state = "chargement bibliothèques"
            val nativeDir = context.applicationInfo.nativeLibraryDir
            val eng = com.mobiinfer.demo.LlamaEngine()
            e = eng
            engine = eng

            // 1) Init backend (HTP/Hexagon v81 + CPU/OpenMP), probe fichier pour le crash-guard.
            state = "init backend"
            val probe = File(context.noBackupFilesDir, "qwen_htp_probe").absolutePath
            eng.init(nativeDir, true, probe)
            if (cancelled(gen)) return
            try { eng.nativeSetCacheDir(cacheDir.absolutePath) } catch (_: Throwable) {}
            val backend = runCatching { eng.nativeGetActiveBackend() }.getOrDefault("?")
            val desc = runCatching { eng.nativeGetBackendDescription() }.getOrDefault("?")
            val sysInfo = runCatching { eng.systemInfo() }.getOrDefault("")
            detail = "backend=$backend desc=$desc\n${sysInfo.take(1200)}"
            Log.i(TAG, "backend=$backend desc=$desc")

            // 2) Configuration modèle Qwen4 (comme model_prefs.xml du clone : élasticité activée).
            eng.setImageTokenLimitsNative(64, 1024)
            eng.setElasticResizeEnabledNative(true)
            eng.setEnableThinkingNative(false)
            eng.setSamplingTemperatureNative(0.6f)
            eng.setDmaPaceModeNative(0)
            try { eng.setResidualProjectionNative("", 0.0f) } catch (_: Throwable) {}

            // 3) Chargement du réseau principal + experts HTP tuilés.
            state = "chargement modèle"
            val t0 = System.currentTimeMillis()
            val rc = eng.load(model.absolutePath, experts.absolutePath, MEMORY_BUDGET_MB, CONTEXT_SIZE)
            if (rc != 0) {
                state = "échec load rc=$rc: ${runCatching { eng.lastErrorNative() }.getOrDefault("")}"
                Log.e(TAG, state)
                return
            }
            Log.i(TAG, "load OK en ${System.currentTimeMillis() - t0} ms")
            if (cancelled(gen)) return

            // 3b) Projecteur vision (mmproj Q8) optionnel, avant prepare().
            val mmproj = File(root, "models/mmproj-Qwen4-35B-A3B-Q8_0-pad4320.gguf")
            if (mmproj.isFile) {
                val mrc = try { eng.loadMmproj(mmproj.absolutePath, 4) } catch (_: Throwable) { -1 }
                Log.i(TAG, "loadMmproj rc=$mrc")
                eng.setMinicpmvVersionNative(0)
            }
            if (cancelled(gen)) return

            // 4) Préparation (contexte, cache KV, runtime MoE).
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

            // 5) API locale OpenAI-compatible sur loopback 8080 (consommée par notre backend/UI).
            state = "démarrage API locale"
            val port = eng.startLocalApiWithHostNative("127.0.0.1", LOCAL_API_PORT, "")
            if (port > 0 && !cancelled(gen)) {
                val apiPort = runCatching { eng.localApiPortNative() }.getOrDefault(-1)
                val bindHost = runCatching { eng.localApiBindHostNative() }.getOrDefault("?")
                val keyConfigured = runCatching { !eng.localApiInternalTokenNative().isNullOrEmpty() }.getOrDefault(false)
                val moe = runCatching { eng.nativeMoeStats() }.getOrDefault("").take(900)
                val lowVmem = runCatching { eng.nativeIsLowVmem() }.getOrDefault(false)
                stats = "api_port=$port api_port_natif=$apiPort api_bind=$bindHost api_cle_interne=$keyConfigured " +
                    "low_vmem=$lowVmem\nstats=$moe"
                // Vérification réelle : statut + génération de contrôle avant d'annoncer « prêt ».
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
                        success = true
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
                if (cur != null) cleanupNative(cur)
                if (engine === cur) engine = null
                synchronized(lock) {
                    if (generation == gen) {
                        started = false
                        if (state.startsWith("prêt")) state = "arrêté"
                    }
                }
            }
        }
    }

    // ---------- Validation identité GGUF + inventaire experts ----------

    private fun validateModel(model: File, experts: File): String {
        if (!model.isFile || model.length() < 1024L * 1024L) {
            return "ERREUR modèle absent ou vide: ${model.absolutePath}"
        }
        if (!experts.isDirectory) return "ERREUR dossier experts absent: ${experts.absolutePath}"
        val missing = (0 until EXPECTED_LAYERS).map { File(experts, "layer_%03d.bin".format(it)) }
            .filter { !it.isFile || it.length() == 0L }
        if (missing.isNotEmpty()) {
            return "ERREUR experts incomplets: ${missing.size}/$EXPECTED_LAYERS fichiers absents ou vides"
        }
        val manifest = File(experts, "manifest.json")
        if (!manifest.isFile) return "ERREUR manifest.json des experts absent"
        val expertInfo = try {
            val m = JSONObject(manifest.readText())
            val mo = m.optJSONObject("model")
            val arch = mo?.optString("arch").orEmpty()
            val count = mo?.optInt("expert_count", -1) ?: -1
            val used = mo?.optInt("expert_used_count", -1) ?: -1
            val entries = m.optJSONArray("entries") ?: return "ERREUR manifest experts: entries absent"
            val layers = mutableSetOf<Int>()
            val families = mutableMapOf<Int, MutableSet<String>>()
            for (i in 0 until entries.length()) {
                val e = entries.getJSONObject(i)
                val layer = e.optInt("layer", -1)
                if (layer in 0 until EXPECTED_LAYERS) {
                    layers.add(layer)
                    families.getOrPut(layer) { mutableSetOf() }.add(e.optString("tensor_family"))
                }
                val rf = e.optString("repacked_file")
                if (rf.isNotEmpty()) {
                    val f = File(experts, rf)
                    if (!f.isFile || f.length() == 0L) return "ERREUR tuile experts absente: $rf"
                }
            }
            if (layers.size != EXPECTED_LAYERS) return "ERREUR manifest experts: ${layers.size}/$EXPECTED_LAYERS couches"
            val incomplete = (0 until EXPECTED_LAYERS).filter { (families[it]?.size ?: 0) < 3 }
            if (incomplete.isNotEmpty()) return "ERREUR manifest experts: familles manquantes couches ${incomplete.take(5)}"
            if (arch != "qwen4exp" || count != 256 || used != 8) {
                return "ERREUR manifest experts inattendu: arch=$arch experts=$count top=$used"
            }
            "experts=arch:$arch layers=${layers.size} tensors=${entries.length()} experts:$count top:$used fichiers:ok"
        } catch (e: Exception) {
            "ERREUR lecture manifest experts: ${e.message}"
        }
        if (expertInfo.startsWith("ERREUR")) return expertInfo
        val gguf = try { parseGgufHeader(model) } catch (e: Exception) { "non lisible (${e.message})" }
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
        else -> null // tableaux ignorés
    }

    private fun parseGgufHeader(file: File): String {
        BufferedInputStream(FileInputStream(file)).use { raw ->
            val magic = ByteArray(4)
            DataInputStream(raw).readFully(magic)
            if (String(magic, Charsets.US_ASCII) != "GGUF") return "gguf=magic invalide"
            val version = readU32(raw)
            val tensors = readU64(raw)
            val kvCount = readU64(raw)
            if (kvCount < 0 || kvCount > 100000) return "gguf=v$version tensors=$tensors kv=$kvCount (invalide)"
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
            val sb = StringBuilder("gguf=v$version tensors=$tensors kv=$kvCount")
            for ((k, v) in found) sb.append(' ').append(k).append('=').append(v.take(80))
            return sb.toString()
        }
    }
}
