package com.hexora.harness

import android.content.Context
import android.content.Intent

/**
 * Traduction OEM ColorOS (com.coloros.translate) avec retour du texte traduit, sans app OP15.
 * Lance une Activity transparente qui appelle ACTION_PROCESS_TEXT et attend le resultat.
 */
object OemTranslate {
    private val lock = Object()
    private var waiting = false
    private var result: String? = null

    fun request(context: Context, text: String, timeoutMs: Long = 18000): String {
        if (text.isBlank()) return "texte vide"
        synchronized(lock) {
            if (waiting) return "traduction deja en cours"
            waiting = true
            result = null
        }
        try {
            val i = Intent(context, TranslateProxyActivity::class.java)
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
                .putExtra("text", text)
            context.startActivity(i)
        } catch (e: Exception) {
            complete("Impossible de lancer le traducteur OEM : ${e.message}")
        }
        synchronized(lock) {
            val deadline = System.currentTimeMillis() + timeoutMs
            while (waiting) {
                val rem = deadline - System.currentTimeMillis()
                if (rem <= 0) {
                    waiting = false
                    return "Delai depasse pour la traduction OEM (le traducteur n'a pas repondu)"
                }
                try { lock.wait(rem) } catch (_: InterruptedException) { break }
            }
            return result ?: "(aucune traduction retournee par le moteur OEM)"
        }
    }

    fun complete(value: String?) {
        synchronized(lock) {
            result = value
            waiting = false
            lock.notifyAll()
        }
    }
}
