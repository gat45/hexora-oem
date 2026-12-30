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
    private val lifecycleLock = ReentrantLock(true)
    private val remoteReady = lock.newCondition()
    private var appContext: Context? = null
    private var remote: Messenger? = null
    private var bound = false
    private var connection: ServiceConnection? = null
    private val seq = AtomicInteger(1)
    private class Pending(val owner: Messenger, val latch: CountDownLatch = CountDownLatch(1)) {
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

    private fun disconnectLocked(reason: String) {
        val old = remote
        remote = null
        remoteReady.signalAll()
        for ((id, p) in pending) {
            if (p.owner === old && pending.remove(id, p)) {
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
                        disconnectLocked("liaison remplacee")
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
                        disconnectLocked("service :qwen deconnecte")
                    }
                }
                override fun onBindingDied(name: ComponentName?) {
                    val self = this
                    val appCtx = appContext
                    val c: ServiceConnection?
                    lock.withLock {
                        if (connection !== self) return
                        disconnectLocked("binding :qwen mort")
                        bound = false
                        c = connection
                        connection = null
                    }
                    if (appCtx != null && c != null) runCatching { appCtx.unbindService(c) }
                }
                override fun onNullBinding(name: ComponentName?) {
                    val self = this
                    val appCtx = appContext
                    val c: ServiceConnection?
                    lock.withLock {
                        if (connection !== self) return
                        disconnectLocked("binding :qwen nul")
                        bound = false
                        c = connection
                        connection = null
                    }
                    if (appCtx != null && c != null) runCatching { appCtx.unbindService(c) }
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

    private fun resetBinding(owner: Messenger) {
        val old = lock.withLock {
            if (remote !== owner) return
            val c = connection ?: return
            connection = null
            bound = false
            disconnectLocked("liaison terminee")
            c
        }
        runCatching { appContext?.unbindService(old) }
    }

    private fun waitRemote(timeoutMs: Long): Messenger? {
        val deadline = System.nanoTime() + TimeUnit.MILLISECONDS.toNanos(timeoutMs)
        lock.withLock {
            while (bound && remote == null) {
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

    private fun call(ctx: Context, build: (Int) -> Message, timeoutMs: Long,
                     sent: (Messenger) -> Unit = {}): String {
        val deadline = android.os.SystemClock.elapsedRealtime() + timeoutMs
        ensureBound(ctx)
        val rm = waitRemote(minOf(timeoutMs, 4000L))
            ?: return "erreur: service :qwen indisponible"
        val id = seq.getAndIncrement()
        val p = Pending(rm)
        lock.withLock {
            if (remote !== rm) return "erreur: liaison :qwen remplacee"
            pending[id] = p
        }
        return try {
            val m = build(id)
            m.replyTo = replyMessenger
            sent(rm)
            rm.send(m)
            val remaining = deadline - android.os.SystemClock.elapsedRealtime()
            if (p.latch.await(remaining.coerceAtLeast(0L), TimeUnit.MILLISECONDS))
                p.reply ?: "erreur: reponse IPC vide"
            else "erreur: delai IPC :qwen depasse"
        } catch (_: InterruptedException) {
            Thread.currentThread().interrupt()
            "erreur: IPC interrompu"
        } catch (e: android.os.RemoteException) {
            if (!rm.binder.isBinderAlive) resetBinding(rm)
            "erreur IPC :qwen: ${e.javaClass.simpleName}"
        } finally {
            pending.remove(id, p)
        }
    }

    fun ensureStarted(ctx: Context, timeoutMs: Long = 4000L): String = lifecycleLock.withLock {
        val end = android.os.SystemClock.elapsedRealtime() + timeoutMs
        fun remaining() = (end - android.os.SystemClock.elapsedRealtime()).coerceAtLeast(0L)
        val app = ctx.applicationContext
        val start = { id: Int -> Message.obtain(null, QwenIpc.MSG_ENSURE_STARTED, id, 0) }
        var owner: Messenger? = null
        val first = call(app, start, remaining()) { owner = it }
        if (first != "restart") return@withLock first
        val old = owner ?: return@withLock "erreur: liaison absente"
        val binder = old.binder
        val died = CountDownLatch(1)
        val recipient = IBinder.DeathRecipient { died.countDown() }
        try {
            try { binder.linkToDeath(recipient, 0) }
            catch (_: android.os.RemoteException) { died.countDown() }
            if (!died.await(remaining(), TimeUnit.MILLISECONDS) || binder.isBinderAlive)
                return@withLock "erreur: ancien processus :qwen encore actif"
        } catch (_: InterruptedException) {
            Thread.currentThread().interrupt()
            return@withLock "erreur: redemarrage interrompu"
        } finally {
            runCatching { binder.unlinkToDeath(recipient, 0) }
        }
        resetBinding(old)
        if (remaining() == 0L) return@withLock "erreur: delai redemarrage :qwen"
        val next = call(app, start, remaining())
        if (next == "restart") "erreur: seconde demande de recyclage :qwen" else next
    }

    fun status(ctx: Context, timeoutMs: Long = 8000L): String =
        call(ctx, { id -> Message.obtain(null, QwenIpc.MSG_STATUS, id, 0) }, timeoutMs)

    fun ensureVision(ctx: Context, timeoutMs: Long = 45000L): String =
        call(ctx, { id -> Message.obtain(null, QwenIpc.MSG_ENSURE_VISION, id, 0) }, timeoutMs)

    fun stop(ctx: Context, waitMs: Long = 0L): String = lifecycleLock.withLock {
        val safe = waitMs.coerceIn(0L, 30000L)
        call(ctx, { id -> Message.obtain(null, QwenIpc.MSG_STOP, id, safe.toInt()) },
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
        return r.takeUnless { it.startsWith("erreur") }.orEmpty()
    }

    fun isProcessAlive(ctx: Context): Boolean =
        status(ctx, 1500L).let { !it.startsWith("erreur") }
}
