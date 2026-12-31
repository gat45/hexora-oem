package com.hexora.harness

import android.app.Service
import android.content.Intent
import android.os.Handler
import android.os.HandlerThread
import android.os.Looper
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
        lifecycleHandler.post {
            try {
                QwenEngineHost.ensureStarted(applicationContext)
            } catch (t: Throwable) {
                Log.e(tag, "demarrage moteur: ${t.message}", t)
            }
        }
    }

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
        var restartAfterReply = false
        try {
            when (msg.what) {
                QwenIpc.MSG_ENSURE_STARTED -> {
                    if (QwenEngineHost.isPoisoned()) {
                        // Marqueur de test HX40 : desactive le redemarrage automatique pour
                        // ne pas masquer une corruption native (fichier cree/supprime par hote).
                        val noRestart = java.io.File(filesDir, "qwen_no_restart").isFile
                        if (noRestart) {
                            Log.w(tag, "moteur empoisonne -> redemarrage :qwen DESACTIVE (marqueur)")
                            reply = "empoisonne: redemarrage :qwen desactive (marqueur qwen_no_restart present)"
                        } else {
                            // Processus isole : le tuer permet au superviseur de repartir sur un
                            // moteur natif neuf sans toucher au backend ni a l'UI.
                            Log.w(tag, "moteur empoisonne -> redemarrage du processus :qwen")
                            reply = "restart"
                            restartAfterReply = true
                        }
                    } else {
                        QwenEngineHost.ensureStarted(applicationContext)
                        reply = "ok"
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
        if (restartAfterReply) {
            // A03 : tuer depuis le looper principal ; worker.quitSafely() dans onDestroy
            // n'annule pas ce message (contrairement a un post sur le HandlerThread).
            Handler(Looper.getMainLooper()).postDelayed({
                Log.w(tag, "redemarrage :qwen : kill apres reponse")
                Process.killProcess(Process.myPid())
            }, 150L)
        }
    }
}
