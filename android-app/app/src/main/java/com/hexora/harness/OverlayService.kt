package com.hexora.harness

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.Service
import android.content.Intent
import android.graphics.Color
import android.graphics.PixelFormat
import android.graphics.drawable.GradientDrawable
import android.os.IBinder
import android.provider.Settings
import android.view.Gravity
import android.view.MotionEvent
import android.view.WindowManager
import android.widget.TextView
import kotlin.math.abs

/** Bouton flottant (overlay) Hexora Harness : orbe cyan deplacable, clic = ouvre l'app. */
class OverlayService : Service() {
    companion object {
        @Volatile var active: Boolean = false
    }

    private lateinit var wm: WindowManager
    private var orb: TextView? = null

    override fun onCreate() {
        super.onCreate()
        val nm = getSystemService(NotificationManager::class.java)
        nm.createNotificationChannel(NotificationChannel("overlay", "Bouton flottant Hexora", NotificationManager.IMPORTANCE_LOW))
        val notif = Notification.Builder(this, "overlay")
            .setSmallIcon(android.R.drawable.ic_menu_compass)
            .setContentTitle("Hexora Harness")
            .setContentText("Bouton flottant actif")
            .build()
        startForeground(3, notif)
        if (!Settings.canDrawOverlays(this)) {
            active = false
            stopSelf()
            return
        }
        wm = getSystemService(WINDOW_SERVICE) as WindowManager
        val d = resources.displayMetrics.density
        val size = (56 * d).toInt()
        val tv = TextView(this).apply {
            text = "H"
            textSize = 22f
            gravity = Gravity.CENTER
            setTextColor(Color.parseColor("#062430"))
            background = GradientDrawable().apply {
                shape = GradientDrawable.OVAL
                setColor(Color.parseColor("#83E5FF"))
            }
            elevation = 8 * d
        }
        val p = WindowManager.LayoutParams(
            size, size,
            WindowManager.LayoutParams.TYPE_APPLICATION_OVERLAY,
            WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE,
            PixelFormat.TRANSLUCENT,
        ).apply {
            gravity = Gravity.TOP or Gravity.START
            x = (12 * d).toInt()
            y = (240 * d).toInt()
        }
        var downX = 0f
        var downY = 0f
        var startX = 0
        var startY = 0
        var moved = false
        tv.setOnTouchListener { v, ev ->
            when (ev.action) {
                MotionEvent.ACTION_DOWN -> {
                    downX = ev.rawX; downY = ev.rawY; startX = p.x; startY = p.y; moved = false
                }
                MotionEvent.ACTION_MOVE -> {
                    val dx = ev.rawX - downX
                    val dy = ev.rawY - downY
                    if (abs(dx) > 8 || abs(dy) > 8) moved = true
                    p.x = startX + dx.toInt()
                    p.y = startY + dy.toInt()
                    try { wm.updateViewLayout(v, p) } catch (_: Exception) { try { wm.removeView(v) } catch (_: Exception) {}; stopSelf() }
                }
                MotionEvent.ACTION_UP -> {
                    if (!moved) {
                        val i = Intent(this@OverlayService, MainActivity::class.java)
                            .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_SINGLE_TOP)
                        try { startActivity(i) } catch (_: Exception) {}
                    }
                }
            }
            true
        }
        try {
            wm.addView(tv, p)
            orb = tv
            active = true
        } catch (_: Exception) {
            active = false
            stopSelf()
        }
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int = START_STICKY

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onDestroy() {
        active = false
        orb?.let { try { wm.removeView(it) } catch (_: Exception) {} }
        orb = null
        super.onDestroy()
    }
}
