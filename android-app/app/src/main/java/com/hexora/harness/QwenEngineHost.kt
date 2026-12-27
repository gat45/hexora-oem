package com.hexora.harness

import android.content.Context
import android.util.Log
import java.io.File

/**
 * Héberge le moteur d'inférence Qwen4 cloné (MobiInfer) dans le process de notre app.
 *
 * Charge libmobiinfer.so (via com.mobiinfer.demo.LlamaEngine), ouvre le modèle Qwen4 déplacé
 * dans les données de l'app (/data/user/0/com.hexora.harness/files/models/qwen4-35b-a3b-q40)
 * et démarre l'API locale OpenAI-compatible sur 127.0.0.1:8080. Le backend Node du harnais
 * (fournisseur qwen4 -> http://127.0.0.1:8080/v1) et l'UI utilisent ensuite ce moteur.
 */
object QwenEngineHost {
    private const val TAG = "HexoraQwen"
    private const val MODEL_DIR = "models/qwen4-35b-a3b-q40"
    // Mêmes réglages que le clone MobiInfer sur cet appareil (model_prefs.xml : budget 11200 Mo,
    // élastique activé, contexte 16384) pour que le routage MoE reste dans la plage valide.
    // Budget effectif élastique calculé par MobiInfer sur ce 16 Go : (15846-3169) arrondi = 12600 Mo.
    private const val MEMORY_BUDGET_MB = 12600
    private const val CONTEXT_SIZE = 16384
    private const val LOCAL_API_PORT = 8080

    @Volatile private var state: String = "idle"
    @Volatile private var detail: String = ""
    @Volatile private var started = false
    private var engine: com.mobiinfer.demo.LlamaEngine? = null

    fun status(): String = if (detail.isBlank()) state else "$state\n$detail"

    @Synchronized
    fun ensureStarted(context: Context) {
        if (started) return
        started = true
        state = "démarrage"
        val app = context.applicationContext
        Thread({
            try {
                // Laisse le backend Node et le pont se stabiliser avant la grosse allocation.
                Thread.sleep(1500)
                load(app)
            } catch (t: Throwable) {
                state = "erreur: ${t.javaClass.simpleName}: ${t.message}"
                Log.e(TAG, "chargement moteur: ${t.message}", t)
            }
        }, "hexora-qwen-load").start()
    }

    @Synchronized
    fun stop() {
        val e = engine ?: return
        try { e.stopLocalApiNative() } catch (_: Throwable) {}
        try { e.unload() } catch (_: Throwable) {}
        try { e.shutdown() } catch (_: Throwable) {}
        engine = null
        started = false
        state = "arrêté"
    }

    private fun load(context: Context) {
        val root = File(context.filesDir, MODEL_DIR)
        val model = File(root, "models/qwen4-les-hexagon.gguf")
        val experts = File(root, "experts-htp-tiled")
        val cacheDir = File(context.cacheDir, "qwen4").apply { mkdirs() }
        if (!model.isFile || !experts.isDirectory) {
            state = "modèle absent: ${model.absolutePath}"
            Log.e(TAG, state)
            return
        }

        state = "chargement bibliothèques"
        val nativeDir = context.applicationInfo.nativeLibraryDir
        val e = com.mobiinfer.demo.LlamaEngine()
        engine = e

        // 1) Init backend (HTP/Hexagon v81 + CPU/OpenMP), probe fichier pour le crash-guard.
        state = "init backend"
        val probe = File(context.noBackupFilesDir, "qwen_htp_probe").absolutePath
        e.init(nativeDir, true, probe)
        try { e.nativeSetCacheDir(cacheDir.absolutePath) } catch (_: Throwable) {}
        val backend = runCatching { e.nativeGetActiveBackend() }.getOrDefault("?")
        val desc = runCatching { e.nativeGetBackendDescription() }.getOrDefault("?")
        val sysInfo = runCatching { e.systemInfo() }.getOrDefault("")
        detail = "backend=$backend desc=$desc\n${sysInfo.take(1200)}"
        Log.i(TAG, "backend=$backend desc=$desc")

        // 2) Configuration modèle Qwen4 (comme model_prefs.xml du clone : élasticité activée).
        e.setImageTokenLimitsNative(64, 1024)
        e.setElasticResizeEnabledNative(true)
        e.setEnableThinkingNative(false)
        e.setSamplingTemperatureNative(0.6f)
        e.setDmaPaceModeNative(0)
        try { e.setResidualProjectionNative("", 0.0f) } catch (_: Throwable) {}

        // 3) Chargement du réseau principal + experts HTP tuilés.
        state = "chargement modèle"
        val t0 = System.currentTimeMillis()
        val rc = e.load(model.absolutePath, experts.absolutePath, MEMORY_BUDGET_MB, CONTEXT_SIZE)
        if (rc != 0) {
            state = "échec load rc=$rc: ${runCatching { e.lastErrorNative() }.getOrDefault("")}"
            Log.e(TAG, state)
            return
        }
        Log.i(TAG, "load OK en ${System.currentTimeMillis() - t0} ms")

        // 3b) Projecteur vision (mmproj Q8) optionnel, avant prepare().
        val mmproj = File(root, "models/mmproj-Qwen4-35B-A3B-Q8_0-pad4320.gguf")
        if (mmproj.isFile) {
            val mrc = try { e.loadMmproj(mmproj.absolutePath, 4) } catch (t: Throwable) { -1 }
            Log.i(TAG, "loadMmproj rc=$mrc")
            e.setMinicpmvVersionNative(0)
        }

        // 4) Préparation (contexte, cache KV, runtime MoE).
        state = "préparation"
        val t1 = System.currentTimeMillis()
        val prc = e.prepare()
        if (prc != 0) {
            state = "échec prepare rc=$prc: ${runCatching { e.lastErrorNative() }.getOrDefault("")}"
            Log.e(TAG, state)
            return
        }
        Log.i(TAG, "prepare OK en ${System.currentTimeMillis() - t1} ms; stats=${runCatching { e.nativeMoeStats() }.getOrDefault("").take(300)}")

        // 5) API locale OpenAI-compatible sur loopback 8080 (consommée par notre backend/UI).
        state = "démarrage API locale"
        val port = e.startLocalApiWithHostNative("127.0.0.1", LOCAL_API_PORT, "")
        if (port > 0) {
            state = "prêt (port $port)"
            Log.i(TAG, "Qwen4 prêt sur http://127.0.0.1:$port/v1")
        } else {
            state = "échec API locale rc=$port: ${runCatching { e.lastErrorNative() }.getOrDefault("")}"
            Log.e(TAG, state)
        }
    }
}
