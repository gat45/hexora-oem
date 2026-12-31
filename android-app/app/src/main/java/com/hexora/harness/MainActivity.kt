package com.hexora.harness

import android.annotation.SuppressLint
import android.Manifest
import android.app.Activity
import android.content.Intent
import android.content.pm.PackageManager
import android.graphics.Color
import android.net.Uri
import android.os.Bundle
import android.text.InputType
import android.view.Gravity
import android.view.View
import android.view.ViewGroup
import android.webkit.ValueCallback
import android.webkit.WebChromeClient
import android.webkit.WebResourceError
import android.webkit.WebResourceRequest
import android.webkit.WebView
import android.webkit.WebViewClient
import android.widget.Button
import android.widget.EditText
import android.widget.FrameLayout
import android.widget.LinearLayout
import android.widget.TextView

/**
 * Enveloppe Android unique « Hexora Harness » : WebView plein ecran sur l'UI du harnais
 * (backend Node local dans Termux sur 127.0.0.1:4317, ou backend PC via adb reverse / LAN).
 * Ecran de secours si le serveur n'est pas joignable : saisie de l'URL du backend.
 */
class MainActivity : Activity() {
    private lateinit var web: WebView
    private lateinit var overlay: LinearLayout
    private lateinit var urlInput: EditText
    private var filePathCallback: ValueCallback<Array<Uri>>? = null
    private val fileRequestCode = 1001
    private var retryCount = 0
    private var lastUrl = ""
    private val retry = Runnable { if (lastUrl.isNotEmpty()) web.loadUrl(lastUrl) }
    private val prefs by lazy { getSharedPreferences("hexora", MODE_PRIVATE) }

    @SuppressLint("SetJavaScriptEnabled")
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        window.statusBarColor = Color.parseColor("#080d17")
        window.navigationBarColor = Color.parseColor("#080d17")

        val root = FrameLayout(this)
        web = WebView(this).apply {
            setBackgroundColor(Color.parseColor("#080d17"))
            settings.javaScriptEnabled = true
            settings.domStorageEnabled = true
            settings.allowFileAccess = true
            settings.mediaPlaybackRequiresUserGesture = false
            settings.loadWithOverviewMode = true
            settings.useWideViewPort = true
        }
        web.webChromeClient = object : WebChromeClient() {
            override fun onShowFileChooser(
                webView: WebView,
                callback: ValueCallback<Array<Uri>>,
                params: FileChooserParams,
            ): Boolean {
                filePathCallback?.onReceiveValue(null)
                filePathCallback = callback
                return try {
                    startActivityForResult(params.createIntent(), fileRequestCode)
                    true
                } catch (e: Exception) {
                    filePathCallback = null
                    false
                }
            }
        }
        web.webViewClient = object : WebViewClient() {
            private var requestFailed = false
            override fun shouldOverrideUrlLoading(view: WebView?, request: WebResourceRequest?): Boolean {
                val target = request?.url ?: return true
                val current = try { android.net.Uri.parse(lastUrl) } catch (_: Exception) { null }
                val same = current != null && target.scheme == current.scheme &&
                    target.host == current.host && target.port == current.port
                if (!same && request.isForMainFrame && request.hasGesture() &&
                    (target.scheme == "https" || target.scheme == "http")) {
                    // Lien touché par l'utilisateur (source web, connexion Gmail) : navigateur externe.
                    try {
                        startActivity(android.content.Intent(android.content.Intent.ACTION_VIEW, target)
                            .addCategory(android.content.Intent.CATEGORY_BROWSABLE))
                    } catch (_: Exception) {}
                }
                return !same // navigation hors backend bloquée dans la WebView
            }
            override fun onPageStarted(view: WebView?, url: String?, favicon: android.graphics.Bitmap?) {
                requestFailed = false
            }
            override fun onPageFinished(view: WebView?, url: String?) {
                if (requestFailed) return
                web.removeCallbacks(retry)
                retryCount = 0
                overlay.visibility = View.GONE
            }

            override fun onReceivedError(view: WebView?, request: WebResourceRequest?, error: WebResourceError?) {
                if (request?.isForMainFrame != true) return
                // Le backend embarque demarre en quelques centaines de ms : on reessaie avant d'afficher l'ecran de secours.
                requestFailed = true
                web.removeCallbacks(retry)
                if (retryCount < 8) {
                    retryCount++
                    web.postDelayed(retry, 1200)
                } else {
                    showOverlay()
                }
            }
        }
        root.addView(web, FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT))

        overlay = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            gravity = Gravity.CENTER
            setBackgroundColor(Color.parseColor("#F2080D17"))
            setPadding(64, 64, 64, 64)
            visibility = View.GONE
        }
        val title = TextView(this).apply {
            text = "Hexora Harness"
            textSize = 24f
            setTextColor(Color.parseColor("#E9EFFF"))
            gravity = Gravity.CENTER
        }
        val sub = TextView(this).apply {
            text = "Backend injoignable. Lance-le sur le telephone (Termux : cd hexora-harness/backend && node src/server.mjs), ou saisis l'URL du PC (adb reverse tcp:4317 tcp:4317, ou http://IP_DU_PC:4317)."
            textSize = 13f
            setTextColor(Color.parseColor("#93A4C4"))
            setPadding(0, 28, 0, 12)
        }
        urlInput = EditText(this).apply {
            setText(prefs.getString("url", "http://127.0.0.1:4317"))
            inputType = InputType.TYPE_TEXT_VARIATION_URI
            setTextColor(Color.WHITE)
            hint = "http://127.0.0.1:4317"
        }
        val openBtn = Button(this).apply {
            text = "Ouvrir"
            setOnClickListener {
                val base = normalize(urlInput.text.toString())
                if (!isAllowedBackend(base)) {
                    android.widget.Toast.makeText(this@MainActivity, "URL refusée : http(s) loopback ou réseau local (192.168.x / 10.x / 172.16-31.x) uniquement", android.widget.Toast.LENGTH_LONG).show()
                    return@setOnClickListener
                }
                prefs.edit().putString("url", base).apply()
                this@MainActivity.overlay.visibility = View.GONE
                web.removeCallbacks(retry)
                retryCount = 0
                lastUrl = withLocalToken(base)
                web.loadUrl(lastUrl)
            }
        }
        overlay.addView(title)
        overlay.addView(sub)
        overlay.addView(urlInput)
        overlay.addView(openBtn)
        root.addView(overlay, FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT))
        setContentView(root)
        if (android.os.Build.VERSION.SDK_INT >= 33 &&
            checkSelfPermission(android.Manifest.permission.POST_NOTIFICATIONS) != android.content.pm.PackageManager.PERMISSION_GRANTED) {
            try { requestPermissions(arrayOf(android.Manifest.permission.POST_NOTIFICATIONS), 1002) } catch (_: Exception) {}
        }

        val defaultBase = "http://127.0.0.1:4317"
        // A01 : ne jamais faire confiance a l'extra URL d'une activite exportee.
        val intentBase = intent?.getStringExtra("url")?.let { normalize(it) }?.takeIf { isAllowedBackend(it) }
        val savedBase = prefs.getString("url", null)?.let { normalize(it) }?.takeIf { isAllowedBackend(it) }
        val startBase = intentBase ?: savedBase ?: defaultBase
        val startUrl = withLocalToken(startBase)
        lastUrl = startUrl
        try {
            startForegroundService(Intent(this, BridgeService::class.java))
        } catch (_: Exception) { /* pont natif optionnel si refus OS */ }
        if (checkSelfPermission(Manifest.permission.RECORD_AUDIO) != PackageManager.PERMISSION_GRANTED) {
            try { requestPermissions(arrayOf(Manifest.permission.RECORD_AUDIO), 77) } catch (_: Exception) {}
        }
        web.loadUrl(startUrl)
    }

    private fun normalize(raw: String): String {
        var u = raw.trim()
        if (!u.startsWith("http://") && !u.startsWith("https://")) u = "http://$u"
        return u.trimEnd('/')
    }

    /** Autorise uniquement http(s) vers loopback ou un réseau privé (PC avec adb reverse / LAN). */
    private fun isAllowedBackend(url: String): Boolean {
        return try {
            val uri = android.net.Uri.parse(url)
            val scheme = uri.scheme?.lowercase()
            if (scheme != "http" && scheme != "https") return false
            if (!uri.userInfo.isNullOrEmpty()) return false
            val host = uri.host?.lowercase() ?: return false
            if (host == "127.0.0.1" || host == "localhost" || host == "::1") return true
            val parts = host.split(".")
            if (parts.size == 4 && parts.all { val n = it.toIntOrNull(); n != null && n in 0..255 }) {
                val a = parts[0].toInt()
                val b = parts[1].toInt()
                return a == 10 || (a == 192 && b == 168) || (a == 172 && b in 16..31)
            }
            false
        } catch (_: Exception) { false }
    }

    /** Vrai uniquement pour le backend local exact (http, 127.0.0.1/localhost, port 4317). */
    private fun isLocalBackend(base: String): Boolean {
        return try {
            val uri = android.net.Uri.parse(base)
            val scheme = uri.scheme?.lowercase()
            val host = uri.host?.lowercase()
            scheme == "http" && uri.userInfo == null &&
                (host == "127.0.0.1" || host == "localhost") &&
                uri.port == 4317 &&
                (uri.path.isNullOrEmpty() || uri.path == "/") &&
                uri.query.isNullOrEmpty() && uri.fragment.isNullOrEmpty()
        } catch (_: Exception) { false }
    }

    /** Ajoute le jeton d'installation au backend local exact uniquement. */
    private fun withLocalToken(base: String): String {
        if (!isLocalBackend(base)) return base
        val token = BridgeService.getOrCreateToken(this)
        // Jeton dans le fragment (#) : jamais envoyé au serveur dans l'URL HTTP ni journalisé.
        return "$base#token=$token"
    }

    private fun showOverlay() {
        runOnUiThread { overlay.visibility = View.VISIBLE }
    }

    @Deprecated("Deprecated in Java")
    override fun onActivityResult(requestCode: Int, resultCode: Int, data: Intent?) {
        if (requestCode == fileRequestCode) {
            val results = if (resultCode == RESULT_OK && data != null) {
                val clip = data.clipData
                if (clip != null) Array(clip.itemCount) { clip.getItemAt(it).uri } else data.data?.let { arrayOf(it) }
            } else null
            filePathCallback?.onReceiveValue(results)
            filePathCallback = null
            return
        }
        super.onActivityResult(requestCode, resultCode, data)
    }

    @Deprecated("Deprecated in Java")
    override fun onBackPressed() {
        if (web.canGoBack()) web.goBack() else super.onBackPressed()
    }

    override fun onDestroy() {
        try { filePathCallback?.onReceiveValue(null) } catch (_: Exception) {}
        filePathCallback = null
        lastUrl = ""
        try { web.removeCallbacks(retry) } catch (_: Exception) {}
        try { web.stopLoading() } catch (_: Exception) {}
        try { (web.parent as? ViewGroup)?.removeView(web) } catch (_: Exception) {}
        try { web.destroy() } catch (_: Exception) {}
        super.onDestroy()
    }
}
