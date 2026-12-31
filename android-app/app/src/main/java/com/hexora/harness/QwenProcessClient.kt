package com.hexora.harness

import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.content.ServiceConnection
import android.os.Handler
import android.os.HandlerThread
import android.os.IBinder
import android.os.Message
import android.os.Messenger
import android.util.Log
import java.io.File
import java.util.concurrent.ConcurrentHashMap
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicInteger
import java.util.concurrent.locks.ReentrantLock
import kotlin.concurrent.withLock

/**
 * Client IPC du processus principal vers le processus moteur :qwen.
 * Toutes les methodes sont bloquantes avec delai borne ; aucune n'appelle le
 * moteur natif dans le processus principal.
 */
object QwenProcessClient {
    private const val TAG = "HexoraQwenClient"
    private val lock = ReentrantLock()
    private val startLock = Any()
    private val remoteReady = lock.newCondition()
    private var appContext: Context? = null
    private var remote: Messenger? = null
    private var bound = false
    private var connection: ServiceConnection? = null
    private val seq = AtomicInteger(1)
    private class Pending(val latch: CountDownLatch = CountDownLatch(1)) {
        @Volatile var reply: String? = null
    }
    private val pending = ConcurrentHashMap<Int, Pending>()
    private val replyThread = HandlerThread("qwen-ipc-client").apply {
        isDaemon = true
        start()
    }
    private val replyMessenger = Messenger(Handler(replyThread.looper) { msg ->
        val p = pending.remove(msg.what)
        if (p != null) {
            p.reply = msg.data?.getString("reply") ?: ""
            p.latch.countDown()
        }
        true
    })

    private fun failPending(reason: String) {
        for ((id, p) in pending.entries.toList()) {
            if (pending.remove(id, p)) {
                p.reply = "erreur: $reason"
                p.latch.countDown()
            }
        }
    }

    private fun ensureBound(context: Context) {
        val app = context.applicationContext
        appContext = app
        lock.withLock {
            if (remote != null || bound) return
            bound = true
            val conn = object : ServiceConnection {
                override fun onServiceConnected(name: ComponentName?, service: IBinder?) {
                    val self = this
                    lock.withLock {
                        if (connection !== self) return
                        remote = if (service != null) Messenger(service) else null
                        remoteReady.signalAll()
                    }
                }
                override fun onServiceDisconnected(name: ComponentName?) {
                    val self = this
                    lock.withLock {
                        if (connection !== self) return
                        // La liaison Android reste active : on garde bound=true et on ignore
                        // tout rappel tardif d'une ancienne connexion (F2).
                        remote = null
                        remoteReady.signalAll()
                    }
                    failPending("service :qwen deconnecte")
                }
                override fun onBindingDied(name: ComponentName?) {
                    val self = this
                    val appCtx = appContext
                    val c: ServiceConnection?
                    lock.withLock {
                        if (connection !== self) return
                        remote = null
                        bound = false
                        c = connection
                        connection = null
                    }
                    if (appCtx != null && c != null) runCatching { appCtx.unbindService(c) }
                    failPending("binding :qwen mort")
                }
                override fun onNullBinding(name: ComponentName?) {
                    val self = this
                    val appCtx = appContext
                    val c: ServiceConnection?
                    lock.withLock {
                        if (connection !== self) return
                        remote = null
                        bound = false
                        c = connection
                        connection = null
                    }
                    if (appCtx != null && c != null) runCatching { appCtx.unbindService(c) }
                    failPending("binding :qwen nul")
                }
            }
            connection = conn
            try {
                val ok = app.bindService(Intent(app, QwenProcessService::class.java), conn, Context.BIND_AUTO_CREATE)
                if (!ok) {
                    bound = false
                    connection = null
                    Log.e(TAG, "bindService :qwen refuse")
                }
            } catch (t: Throwable) {
                bound = false
                connection = null
                Log.e(TAG, "bindService :qwen: ${t.message}")
            }
        }
    }

    private fun resetBinding() {
        val app = appContext
        lock.withLock {
            val c = connection
            connection = null
            remote = null
            bound = false
            if (app != null && c != null) {
                try { app.unbindService(c) } catch (_: Throwable) {}
            }
        }
    }

    private fun waitRemote(timeoutMs: Long): Messenger? {
        val deadline = System.nanoTime() + TimeUnit.MILLISECONDS.toNanos(timeoutMs)
        lock.withLock {
            while (remote == null) {
                val remain = deadline - System.nanoTime()
                if (remain <= 0) return null
                try {
                    remoteReady.awaitNanos(remain)
                } catch (_: InterruptedException) {
                    Thread.currentThread().interrupt()
                    return null
                }
            }
            return remote
        }
    }

    private fun call(ctx: Context, build: (Int) -> Message, timeoutMs: Long): String {
        ensureBound(ctx)
        val id = seq.getAndIncrement()
        val p = Pending()
        pending[id] = p
        val rm = waitRemote(minOf(timeoutMs, 4000L))
        if (rm == null) {
            pending.remove(id)
            return "erreur: service :qwen indisponible"
        }
        return try {
            val m = build(id)
            m.replyTo = replyMessenger
            rm.send(m)
            if (p.latch.await(timeoutMs, TimeUnit.MILLISECONDS)) {
                p.reply ?: ""
            } else {
                pending.remove(id)
                "erreur: delai IPC :qwen depasse"
            }
        } catch (t: Throwable) {
            pending.remove(id)
            lock.withLock { remote = null }
            "erreur IPC :qwen: ${t.javaClass.simpleName}: ${t.message}"
        }
    }

    fun ensureStarted(ctx: Context, timeoutMs: Long = 4000L): String {
        val app = ctx.applicationContext
        synchronized(startLock) {
            var r = call(app, { id -> Message.obtain(null, QwenIpc.MSG_ENSURE_STARTED, id, 0) }, timeoutMs)
            if (r != "restart") return r
            // A04 : le processus :qwen se tue pour repartir sur un moteur natif neuf.
            // Reessayer activement au lieu de supposer qu'un delai fixe suffit.
            Log.w(TAG, "redemarrage du processus :qwen demande")
            resetBinding()
            val deadline = System.currentTimeMillis() + timeoutMs + 6000L
            var delayMs = 120L
            while (System.currentTimeMillis() < deadline) {
                try { Thread.sleep(delayMs) } catch (_: InterruptedException) {
                    Thread.currentThread().interrupt()
                    return "erreur: attente redemarrage interrompue"
                }
                r = call(app, { id -> Message.obtain(null, QwenIpc.MSG_ENSURE_STARTED, id, 0) },
                    minOf(timeoutMs, 2500L))
                if (!r.startsWith("erreur") && r != "restart") return r
                resetBinding()
                delayMs = (delayMs * 2).coerceAtMost(600L)
            }
            return r.ifEmpty { "erreur: redemarrage :qwen delai depasse" }
        }
    }

    fun status(ctx: Context, timeoutMs: Long = 8000L): String =
        call(ctx, { id -> Message.obtain(null, QwenIpc.MSG_STATUS, id, 0) }, timeoutMs)

    fun ensureVision(ctx: Context, timeoutMs: Long = 45000L): String =
        call(ctx, { id -> Message.obtain(null, QwenIpc.MSG_ENSURE_VISION, id, 0) }, timeoutMs)

    fun stop(ctx: Context, waitMs: Long = 0L): String {
        val safe = waitMs.coerceIn(0L, 30000L)
        return call(ctx, { id -> Message.obtain(null, QwenIpc.MSG_STOP, id, safe.toInt()) },
            safe + 6000L)
    }

    /** Arret sans attente ni nouvelle liaison : utilisable sur le thread principal (onDestroy). */
    fun requestStop() {
        val rm = lock.withLock { remote } ?: return
        try {
            val m = Message.obtain(null, QwenIpc.MSG_STOP, seq.getAndIncrement(), 0)
            m.replyTo = replyMessenger
            rm.send(m)
        } catch (t: Throwable) {
            Log.w(TAG, "arret :qwen non transmis: ${t.message}")
        }
    }

    fun cancelGeneration(ctx: Context): String =
        call(ctx, { id -> Message.obtain(null, QwenIpc.MSG_CANCEL, id, 0) }, 5000L)

    fun telemetry(ctx: Context, timeoutMs: Long = 5000L): String =
        call(ctx, { id -> Message.obtain(null, QwenIpc.MSG_TELEMETRY, id, 0) }, timeoutMs)

    fun resetTelemetry(ctx: Context): String =
        call(ctx, { id -> Message.obtain(null, QwenIpc.MSG_RESET_TELEMETRY, id, 0) }, 5000L)

    fun setHandoffTrace(ctx: Context, enable: Boolean, top8: Boolean = false): String {
        val flags = (if (enable) 1 else 0) or (if (top8) 2 else 0)
        return call(ctx, { id -> Message.obtain(null, QwenIpc.MSG_HANDOFF_SET, id, flags) }, 5000L)
    }

    fun handoffTraceSummary(ctx: Context, timeoutMs: Long = 5000L): String =
        call(ctx, { id -> Message.obtain(null, QwenIpc.MSG_HANDOFF_GET, id, 0) }, timeoutMs)

    fun currentLocalApiKey(ctx: Context): String {
        val r = call(ctx, { id -> Message.obtain(null, QwenIpc.MSG_GET_KEY, id, 0) }, 1500L)
        if (r.isNotEmpty() && !r.startsWith("erreur")) return r
        // Repli : fichier ecrit atomiquement par :qwen dans files/backend/qwen_api.key.
        return try {
            val f = File(File(ctx.filesDir, "backend"), "qwen_api.key")
            if (f.isFile) f.readText().trim() else ""
        } catch (_: Throwable) { "" }
    }

    fun isProcessAlive(ctx: Context): Boolean =
        status(ctx, 1500L).let { !it.startsWith("erreur") }
}
