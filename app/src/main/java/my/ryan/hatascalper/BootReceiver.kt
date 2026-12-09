package my.ryan.hatascalper

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent

/** Hidupkan semula bot selepas telefon dihidupkan atau app dikemas kini. */
class BootReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        if (intent.action == Intent.ACTION_BOOT_COMPLETED || intent.action == Intent.ACTION_MY_PACKAGE_REPLACED) {
            try { BotService.start(context) } catch (_: Exception) { }
        }
    }
}
