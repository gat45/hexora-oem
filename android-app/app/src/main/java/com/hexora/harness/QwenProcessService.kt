package com.hexora.harness

import android.app.Service
import android.content.Intent
import android.os.Handler
import android.os.HandlerThread
import android.os.IBinder
import android.os.Message
import android.os.Messenger
import android.os.Process
import android.util.Log

/**
 * Processus moteur isolé (:qwen). Le moteur Qwen4 et son API locale 8080 vivent
 * ici ; le processus principal (BridgeService/backend) ne les charge jamais.
 * Si le moteur est empoisonné (HX40), le processus :qwen peut être tué et
 * redémarré sans redémarrer l'application ni le backend. C'est un contournement
 * robuste, pas une correction de HX40.
 */
class QwenProcessService : Service() {
    private val tag = "HexoraQwenProc"
    private val worker = HandlerThread("qwen-ipc-service").apply {
        isDaemon = true
        start()
    }
    // Demarrage, arret et chargement vision peuvent durer des dizaines de secondes : ils restent ordonnes
    // entre eux sur leur propre thread, sans bloquer l'etat, l'annulation ni la lecture de la cle.
    private val lifecycle = HandlerThread("qwen-ipc-lifecycle").apply {
        isDaemon = true
        start()
    }
    private val lifecycleHandler = Handler(lifecycle.looper) { msg -> handle(msg); true }
    private val handler = Handler(worker.looper) { msg ->
        when (msg.what) {
            // Copie obligatoire : le message d'origine est recycle au retour de ce rappel.
            QwenIpc.MSG_ENSURE_STARTED, QwenIpc.MSG_ENSURE_VISION, QwenIpc.MSG_STOP ->
                lifecycleHandler.sendMessage(Message.obtain(msg))
            else -> handle(msg)
        }
        true
    }
    private val messenger = Messenger(handler)

    override fun onCreate() {
        super.onCreate()
        Log.i(tag, "service :qwen cree pid=${Process.myPid()}")
        // A status probe or Android reconnect must not launch a new model.
    }

    private val retiring = java.util.concurrent.atomic.AtomicBoolean(false)
    private val retireHandler = Handler(android.os.Looper.getMainLooper())

    override fun onBind(intent: Intent?): IBinder = messenger.binder

    override fun onDestroy() {
        Log.i(tag, "service :qwen detruit pid=${Process.myPid()}")
        try { QwenEngineHost.stop() } catch (_: Throwable) {}
        worker.quitSafely()
        lifecycle.quitSafely()
        super.onDestroy()
    }

    private fun handle(msg: Message) {
        val id = msg.arg1
        var reply = ""
        try {
            when (msg.what) {
                QwenIpc.MSG_ENSURE_STARTED -> {
                    reply = when {
                        retiring.get() -> "restart"
                        QwenEngineHost.ensureStarted(applicationContext) -> "ok"
                        java.io.File(filesDir, "qwen_no_restart").isFile ->
                            "empoisonne: redemarrage :qwen desactive (marqueur qwen_no_restart present)"
                        android.app.Application.getProcessName() != packageName + ":qwen" ->
                            "erreur: redemarrage refuse hors :qwen"
                        else -> {
                            if (retiring.compareAndSet(false, true)) {
                                Log.i(tag, "recyclage :qwen pid=${Process.myPid()}")
                                retireHandler.postDelayed({ Process.killProcess(Process.myPid()) }, 250)
                            }
                            "restart"
                        }
                    }
                }
                QwenIpc.MSG_STATUS -> reply = QwenEngineHost.status()
                QwenIpc.MSG_ENSURE_VISION -> reply = QwenEngineHost.ensureVision(applicationContext)
                QwenIpc.MSG_STOP -> {
                    if (msg.arg2 > 0) {
                        reply = QwenEngineHost.stopAndWait(msg.arg2.toLong())
                    } else {
                        QwenEngineHost.stop()
                        reply = "arrêt demandé"
                    }
                }
                QwenIpc.MSG_CANCEL -> {
                    QwenEngineHost.cancelGeneration()
                    reply = "annulation de génération demandée"
                }
                QwenIpc.MSG_TELEMETRY -> reply = QwenEngineHost.telemetry()
                QwenIpc.MSG_RESET_TELEMETRY -> reply = QwenEngineHost.resetTelemetry()
                QwenIpc.MSG_HANDOFF_SET -> {
                    val enable = (msg.arg2 and 1) != 0
                    val top8 = (msg.arg2 and 2) != 0
                    reply = QwenEngineHost.setHandoffTrace(applicationContext, enable, top8)
                }
                QwenIpc.MSG_HANDOFF_GET -> reply = QwenEngineHost.handoffTraceSummary(applicationContext)
                QwenIpc.MSG_GET_KEY -> reply = QwenEngineHost.currentLocalApiKey()
                else -> reply = "message inconnu ${msg.what}"
            }
        } catch (t: Throwable) {
            reply = "erreur: ${t.javaClass.simpleName}: ${t.message}"
            Log.e(tag, "traitement ${msg.what}: ${t.message}", t)
        }
        if (msg.replyTo != null) {
            try {
                // Messenger ne marshal que des Bundle/Parcelable dans Message.obj :
                // la reponse texte passe donc par data.
                val r = Message.obtain()
                r.what = id
                val b = android.os.Bundle()
                b.putString("reply", reply)
                r.data = b
                msg.replyTo.send(r)
            } catch (t: Throwable) {
                Log.w(tag, "reponse IPC impossible: ${t.message}")
            }
        }
    }
}
