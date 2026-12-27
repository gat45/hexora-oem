package com.hexora.harness

import android.content.Context
import android.content.Intent
import java.util.concurrent.CompletableFuture
import java.util.concurrent.TimeUnit
import java.util.concurrent.TimeoutException

/**
 * Traduction OEM ColorOS (com.coloros.translate) sans OP15 Toolkit.
 *
 * Chaque demande possède son propre CompletableFuture (pas de résultat partagé entre appels) :
 * une interruption ou un timeout ne laisse pas l'état "waiting" bloqué, et une demande
 * concurrente est refusée explicitement.
 */
object OemTranslate {
    private val lock = Any()
    private var pending: CompletableFuture<String?>? = null
    private var pendingId: String? = null

    fun request(context: Context, text: String, timeoutMs: Long = 18000): String {
        if (text.isBlank()) return "texte vide"
        val reqId = java.util.UUID.randomUUID().toString()
        val future = CompletableFuture<String?>()
        synchronized(lock) {
            if (pending != null && !pending!!.isDone) return "traduction deja en cours"
            pending = future
            pendingId = reqId
        }
        try {
            val i = Intent(context, TranslateProxyActivity::class.java)
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
                .putExtra("text", text)
                .putExtra("reqId", reqId)
            context.startActivity(i)
        } catch (e: Exception) {
            complete(reqId, "Impossible de lancer le traducteur OEM : ${e.message}")
        }
        return try {
            future.get(timeoutMs, TimeUnit.MILLISECONDS)
                ?: "(aucune traduction retournee par le moteur OEM)"
        } catch (e: TimeoutException) {
            synchronized(lock) {
                if (pending === future) { pending = null; pendingId = null }
            }
            "Delai depasse pour la traduction OEM (le traducteur n'a pas repondu)"
        } catch (e: InterruptedException) {
            Thread.currentThread().interrupt()
            synchronized(lock) {
                if (pending === future) { pending = null; pendingId = null }
            }
            "Traduction interrompue"
        } catch (e: Exception) {
            synchronized(lock) {
                if (pending === future) { pending = null; pendingId = null }
            }
            "Erreur traduction OEM : ${e.message}"
        }
    }

    /** Complète uniquement la demande qui correspond à [reqId] (ignore une réponse tardive). */
    fun complete(reqId: String?, value: String?) {
        val f = synchronized(lock) {
            if (reqId == null || pendingId != reqId) return
            val p = pending
            pending = null
            pendingId = null
            p
        }
        f?.complete(value)
    }
}
