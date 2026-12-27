package com.hexora.harness

import android.content.Context
import android.content.Intent
import org.json.JSONObject
import java.util.concurrent.CompletableFuture
import java.util.concurrent.TimeUnit
import java.util.concurrent.TimeoutException

/**
 * Traduction OEM ColorOS (com.coloros.translate) sans OP15 Toolkit.
 *
 * Reponse structuree (JSON) : provider, status, translated, text, durationMs, requestId.
 * Un panneau ouvert n'est JAMAIS presente comme une traduction (`translated=false`, `text=null`).
 * Chaque demande possede son propre CompletableFuture (pas de resultat partage entre appels) :
 * une interruption ou un timeout ne laisse pas l'etat "waiting" bloque, et une demande
 * concurrente est refusee explicitement. Une reponse tardive d'une autre demande est ignoree.
 */
object OemTranslate {
    private val lock = Any()
    private var pending: CompletableFuture<String?>? = null
    private var pendingId: String? = null

    private fun json(status: String, translated: Boolean, text: String?, detail: String, reqId: String? = null, durationMs: Long? = null): String {
        val o = JSONObject()
            .put("provider", "coloros.translate")
            .put("status", status)
            .put("translated", translated)
            .put("text", text ?: JSONObject.NULL)
            .put("detail", detail)
        if (reqId != null) o.put("requestId", reqId)
        if (durationMs != null) o.put("durationMs", durationMs)
        return o.toString()
    }

    fun request(context: Context, text: String, timeoutMs: Long = 18000): String {
        if (text.isBlank()) return json("error", false, null, "texte vide")
        val reqId = java.util.UUID.randomUUID().toString()
        val started = System.currentTimeMillis()
        val future = CompletableFuture<String?>()
        synchronized(lock) {
            if (pending != null && !pending!!.isDone) return json("busy", false, null, "traduction deja en cours")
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
            complete(reqId, json("error", false, null, "Impossible de lancer le traducteur OEM : ${e.message}", reqId, System.currentTimeMillis() - started))
        }
        return try {
            val value = future.get(timeoutMs, TimeUnit.MILLISECONDS)
            val dur = System.currentTimeMillis() - started
            if (value == null) json("empty", false, null, "aucune reponse du moteur OEM", reqId, dur)
            else {
                // Enrichit la duree sans ecraser le statut renvoye par l'Activity.
                try {
                    val o = JSONObject(value)
                    o.put("durationMs", dur)
                    if (!o.has("requestId")) o.put("requestId", reqId)
                    o.toString()
                } catch (_: Exception) { value }
            }
        } catch (e: TimeoutException) {
            synchronized(lock) {
                if (pending === future) { pending = null; pendingId = null }
            }
            json("timeout", false, null, "le traducteur n'a pas repondu", reqId, System.currentTimeMillis() - started)
        } catch (e: InterruptedException) {
            Thread.currentThread().interrupt()
            synchronized(lock) {
                if (pending === future) { pending = null; pendingId = null }
            }
            json("interrupted", false, null, "traduction interrompue", reqId, System.currentTimeMillis() - started)
        } catch (e: Exception) {
            synchronized(lock) {
                if (pending === future) { pending = null; pendingId = null }
            }
            json("error", false, null, "erreur traduction OEM : ${e.message}", reqId, System.currentTimeMillis() - started)
        }
    }

    /** Complete uniquement la demande qui correspond a [reqId] (ignore une reponse tardive). */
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

    /** Construit la reponse structuree "panneau ouvert, aucune traduction extraite". */
    fun panelOpenResponse(reqId: String?, text: String?, detail: String): String =
        json("panel_open", false, null, detail, reqId).let { base ->
            try {
                val o = JSONObject(base)
                o.put("inputText", text ?: JSONObject.NULL)
                o.toString()
            } catch (_: Exception) { base }
        }

    fun errorResponse(reqId: String?, detail: String): String =
        json("unavailable", false, null, detail, reqId)
}
