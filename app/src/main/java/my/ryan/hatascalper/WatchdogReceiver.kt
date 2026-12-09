package my.ryan.hatascalper

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.os.PowerManager

/** Dikejutkan oleh penggera pengawal: pastikan bot hidup, kemudian jadualkan penggera seterusnya. */
class WatchdogReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        val pm = context.getSystemService(Context.POWER_SERVICE) as PowerManager
        val wl = pm.newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "HataScalper::watchdog")
        wl.acquire(30_000L)          // beri masa bot ambil harga semasa tetingkap ini
        try {
            if (!BotService.running) BotService.start(context)
        } catch (_: Exception) {
        }
        BotService.scheduleWatchdog(context)
    }
}
