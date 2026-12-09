package my.ryan.hatascalper

import android.app.AlarmManager
import android.app.Notification
import android.app.AlarmManager
import android.app.NotificationChannel
import android.app.AlarmManager
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.os.Build
import android.os.IBinder
import android.os.PowerManager
import android.os.SystemClock
import android.util.Log
import androidx.core.app.NotificationCompat
import com.chaquo.python.Python
import com.chaquo.python.android.AndroidPlatform

/** Servis latar depan: menjalankan bot Python (bot.py) tanpa henti. */
class BotService : Service() {

    companion object {
        const val CHANNEL = "bot"
        const val NOTIF_ID = 1
        @Volatile var running = false
        @Volatile private var pythonStarted = false

        /** Penggera pengawal: kejutkan app setiap ~10 minit walaupun telefon dalam mod Doze. */
        fun scheduleWatchdog(ctx: Context) {
            val am = ctx.getSystemService(AlarmManager::class.java) ?: return
            val pi = PendingIntent.getBroadcast(
                ctx, 7, Intent(ctx, WatchdogReceiver::class.java),
                PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT
            )
            am.setAndAllowWhileIdle(AlarmManager.ELAPSED_REALTIME_WAKEUP, SystemClock.elapsedRealtime() + 10 * 60 * 1000L, pi)
        }

        fun start(ctx: Context) {
            val i = Intent(ctx, BotService::class.java)
            if (Build.VERSION.SDK_INT >= 26) ctx.startForegroundService(i) else ctx.startService(i)
        }
    }

    private var wakeLock: PowerManager.WakeLock? = null

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onCreate() {
        super.onCreate()
        val nm = getSystemService(NotificationManager::class.java)
        nm.createNotificationChannel(
            NotificationChannel(CHANNEL, "Bot berjalan", NotificationManager.IMPORTANCE_LOW).apply {
                description = "Menunjukkan bot paper trade sedang berjalan"
            }
        )
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        val open = PendingIntent.getActivity(
            this, 0, Intent(this, MainActivity::class.java),
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT
        )
        val notif: Notification = NotificationCompat.Builder(this, CHANNEL)
            .setSmallIcon(R.drawable.ic_notif)
            .setContentTitle("Hata Scalper sedang berjalan")
            .setContentText("Mod paper · memantau harga 24 jam")
            .setContentIntent(open)
            .setOngoing(true)
            .build()
        if (Build.VERSION.SDK_INT >= 34) {
            startForeground(NOTIF_ID, notif, ServiceInfo.FOREGROUND_SERVICE_TYPE_SPECIAL_USE)
        } else {
            startForeground(NOTIF_ID, notif)
        }

        if (wakeLock == null) {
            val pm = getSystemService(POWER_SERVICE) as PowerManager
            wakeLock = pm.newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "HataScalper::bot").apply {
                setReferenceCounted(false)
                acquire()
            }
        }
        startPython()
        running = true
        scheduleWatchdog(this)
        return START_STICKY
    }

    private fun startPython() {
        synchronized(BotService::class.java) {
            if (pythonStarted) return
            pythonStarted = true
        }
        if (!Python.isStarted()) Python.start(AndroidPlatform(this))
        val dataDir = (getExternalFilesDir(null) ?: filesDir).absolutePath + "/data"
        Thread({
            try {
                Python.getInstance().getModule("android_entry").callAttr("run", dataDir)
            } catch (e: Throwable) {
                Log.e("HataScalper", "Bot Python berhenti", e)
                synchronized(BotService::class.java) { pythonStarted = false }
            }
        }, "bot-python").start()
    }

    override fun onDestroy() {
        running = false
        wakeLock?.let { if (it.isHeld) it.release() }
        wakeLock = null
        super.onDestroy()
    }
}
