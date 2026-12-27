package com.hexora.harness

import android.content.Context
import android.util.Log
import java.io.File
import java.util.concurrent.Executors

/**
 * Héberge le moteur d'inférence Qwen4 cloné (MobiInfer) dans le process de notre app.
 *
 * Cycle de vie sérialisé sur un exécuteur dédié (un seul thread natif) :
 * - ensureStarted() planifie le chargement (init, load, mmproj, prepare, API 8080) ;
 * - stop() planifie la libération (stopLocalApi, unload, shutdown) APRÈS toute tâche en cours ;
 * - en cas d'échec ou d'arrêt demandé pendant le chargement, l'état natif est toujours libéré.
 */
object QwenEngineHost {
    private const val TAG = "HexoraQwen"
    private const val MODEL_DIR = "models/qwen4-35b-a3b-q40"
    // Budget effectif élastique calculé par MobiInfer sur ce 16 Go : (15846-3169) arrondi = 12600 Mo.
    private const val MEMORY_BUDGET_MB = 12600
    private const val CONTEXT_SIZE = 16384
    private const val LOCAL_API_PORT = 8080

    private val lock = Any()
    private val executor = Executors.newSingleThreadExecutor { r ->
        Thread(r, "hexora-qwen-native").apply { isDaemon = true }
    }

    @Volatile private var state: String = "idle"
    @Volatile private var detail: String = ""
    @Volatile private var stats: String = ""
    @Volatile private var started = false
    @Volatile private var stopRequested = false
    private var generation = 0
    private var engine: com.mobiinfer.demo.LlamaEngine? = null

    fun status(): String = buildString {
        append(state)
        if (detail.isNotBlank()) append('\n').append(detail)
        if (stats.isNotBlank()) append('\n').append(stats)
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
            stats = ""
        }
        executor.execute {
            try {
                Thread.sleep(1500)
                load(app, gen)
            } catch (e: InterruptedException) {
                Thread.currentThread().interrupt()
            } catch (t: Throwable) {
                state = "erreur: ${t.javaClass.simpleName}: ${t.message}"
                Log.e(TAG, "chargement moteur: ${t.message}", t)
            }
        }
    }

    /** Demande l'arrêt ; la libération native s'exécute après la tâche en cours sur le même thread. */
    fun stop() {
        synchronized(lock) {
            stopRequested = true
            generation += 1
            started = false
        }
        executor.execute {
            val e = engine
            engine = null
            if (e != null) cleanupNative(e)
            state = "arrêté"
            detail = ""
            stats = ""
        }
    }

    private fun cancelled(gen: Int): Boolean = stopRequested || generation != gen

    private fun cleanupNative(e: com.mobiinfer.demo.LlamaEngine) {
        try { e.stopLocalApiNative() } catch (_: Throwable) {}
        try { e.unload() } catch (_: Throwable) {}
        try { e.shutdown() } catch (_: Throwable) {}
    }

    private fun load(context: Context, gen: Int) {
        val root = File(context.filesDir, MODEL_DIR)
        val model = File(root, "models/qwen4-les-hexagon.gguf")
        val experts = File(root, "experts-htp-tiled")
        val cacheDir = File(context.cacheDir, "qwen4").apply { mkdirs() }
        if (!model.isFile || !experts.isDirectory) {
            state = "modèle absent: ${model.absolutePath}"
            synchronized(lock) { if (generation == gen) started = false }
            Log.e(TAG, state)
            return
        }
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
                success = true
                state = "prêt (port $port)"
                stats = "stats=${runCatching { eng.nativeMoeStats() }.getOrDefault("").take(600)}"
                Log.i(TAG, "Qwen4 prêt sur http://127.0.0.1:$port/v1")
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
                    if (generation == gen) started = false
                }
                if (state.startsWith("prêt")) state = "arrêté"
            }
        }
    }
}
