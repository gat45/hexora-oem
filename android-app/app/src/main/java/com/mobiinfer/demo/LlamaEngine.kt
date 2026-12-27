package com.mobiinfer.demo

/**
 * Passerelle JNI minimale vers le moteur d'inférence cloné MobiInfer (libmobiinfer.so).
 *
 * Les symboles exportés par libmobiinfer.so sont Java_com_mobiinfer_demo_LlamaEngine_* :
 * le package et le nom de classe doivent donc rester com.mobiinfer.demo.LlamaEngine.
 * Les signatures des méthodes natives doivent correspondre exactement aux fonctions JNI C.
 */
class LlamaEngine {
    companion object {
        init {
            // Comme le clone : précharge le variant CPU optimisé (v86) s'il existe.
            try { System.loadLibrary("ggml-cpu-v86") } catch (_: Throwable) {}
            System.loadLibrary("mobiinfer")
        }
    }

    // --- Cycle de vie / backend ---
    external fun init(nativeLibDir: String, allowHtp: Boolean, probePath: String?)
    external fun nativeGetActiveBackend(): String
    external fun nativeGetBackendDescription(): String
    external fun nativeIsLowVmem(): Boolean
    external fun nativeSetCacheDir(cacheDir: String)
    external fun setDmaPaceModeNative(mode: Int)
    external fun setElasticResizeEnabledNative(enabled: Boolean)
    external fun setImageTokenLimitsNative(minTokens: Int, maxTokens: Int)
    external fun setEnableThinkingNative(enable: Boolean)
    external fun setSamplingTemperatureNative(temp: Float)
    external fun setMinicpmvVersionNative(version: Int)
    external fun setResidualProjectionNative(path: String, scale: Float): Int

    // --- Chargement modèle / experts / vision ---
    external fun load(modelPath: String, expertsPath: String?, memoryBudgetMb: Int, contextSize: Int): Int
    external fun loadMmproj(mmprojPath: String, imageMaxSliceNums: Int): Int
    external fun prepare(): Int
    external fun lastErrorNative(): String
    external fun systemInfo(): String
    external fun nativeMoeStats(): String
    external fun readPerformanceStatsNative(): DoubleArray?
    external fun resetPerformanceStatsNative()
    external fun getLocalApiTelemetryJsonNative(): String?
    external fun resetLocalApiTelemetryNative()
    external fun wasContextTruncatedNative(): Boolean

    // --- API locale OpenAI-compatible (servie par le moteur dans notre process) ---
    external fun startLocalApiWithHostNative(host: String?, port: Int, key: String?): Int
    external fun stopLocalApiNative()
    external fun localApiPortNative(): Int
    external fun localApiBindHostNative(): String
    external fun localApiInternalTokenNative(): String

    // --- Arrêt / libération ---
    external fun nativeCancelGeneration()
    external fun unload()
    external fun shutdown()

    /** Callback JNI optionnel appelé pendant le prefill (GetMethodID sur cette classe). */
    fun onPrefillProgressFromNative(processed: Int, total: Int, cache: Int, timeMs: Long) {
        // pas d'UI progressive pour l'instant
    }
}
