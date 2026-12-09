package my.ryan.hatascalper

import android.Manifest
import android.annotation.SuppressLint
import android.content.Intent
import android.content.pm.PackageManager
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.os.PowerManager
import android.provider.Settings
import android.webkit.JavascriptInterface
import android.webkit.WebResourceError
import android.webkit.WebResourceRequest
import android.webkit.WebView
import android.webkit.WebViewClient
import androidx.activity.OnBackPressedCallback
import androidx.appcompat.app.AppCompatActivity
import androidx.core.app.ActivityCompat
import androidx.core.content.ContextCompat

/** Skrin utama: papan pemuka bot (dashboard.html) dalam WebView. */
class MainActivity : AppCompatActivity() {

    private lateinit var web: WebView
    private val handler = Handler(Looper.getMainLooper())
    private val url = "http://127.0.0.1:8765/"

    private val loadingHtml = """
        <html><body style="margin:0;background:#1b1c24;color:#eceaf6;font-family:sans-serif;
        display:flex;align-items:center;justify-content:center;height:100vh;text-align:center">
        <div><div style="width:64px;height:64px;margin:0 auto 18px;border-radius:50%;
        border:4px solid #2a2b37;border-top-color:#9d8cff;animation:s 1s linear infinite"></div>
        <div style="font-size:18px">Memulakan bot…</div>
        <div style="color:#8d8ca3;font-size:14px;margin-top:6px">Kali pertama boleh ambil masa 10–20 saat</div></div>
        <style>@keyframes s{to{transform:rotate(360deg)}}</style></body></html>
    """.trimIndent()

    @SuppressLint("SetJavaScriptEnabled")
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        web = WebView(this)
        setContentView(web)
        web.setBackgroundColor(0xFF1B1C24.toInt())
        web.settings.javaScriptEnabled = true
        web.settings.domStorageEnabled = true
        web.settings.setSupportMultipleWindows(false)
        web.addJavascriptInterface(Bridge(), "HataApp")
        web.webViewClient = object : WebViewClient() {
            // Eksport data: buka dalam Chrome supaya fail ZIP dimuat turun ke folder Download
            override fun shouldOverrideUrlLoading(view: WebView, req: WebResourceRequest): Boolean {
                val u = req.url
                if (u.path?.startsWith("/api/eksport") == true || (u.host != "127.0.0.1" && u.host != "localhost")) {
                    try { startActivity(Intent(Intent.ACTION_VIEW, u)) } catch (_: Exception) { }
                    return true
                }
                return false
            }
            override fun onReceivedError(view: WebView, req: WebResourceRequest, err: WebResourceError) {
                if (req.isForMainFrame) retrySoon()
            }
        }
        onBackPressedDispatcher.addCallback(this, object : OnBackPressedCallback(true) {
            override fun handleOnBackPressed() { moveTaskToBack(true) }   // bot terus berjalan
        })

        askNotificationPermission()
        BotService.start(this)
        askBatteryExemption()

        web.loadDataWithBaseURL(null, loadingHtml, "text/html", "utf-8", null)
        handler.postDelayed({ web.loadUrl(url) }, 2500)
    }

    private fun retrySoon() {
        web.loadDataWithBaseURL(null, loadingHtml, "text/html", "utf-8", null)
        handler.removeCallbacksAndMessages(null)
        handler.postDelayed({ web.loadUrl(url) }, 2000)
    }

    private fun askNotificationPermission() {
        if (Build.VERSION.SDK_INT >= 33 &&
            ContextCompat.checkSelfPermission(this, Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED
        ) {
            ActivityCompat.requestPermissions(this, arrayOf(Manifest.permission.POST_NOTIFICATIONS), 1)
        }
    }

    @SuppressLint("BatteryLife")
    private fun askBatteryExemption() {
        val pm = getSystemService(POWER_SERVICE) as PowerManager
        if (!pm.isIgnoringBatteryOptimizations(packageName)) {
            try {
                startActivity(Intent(Settings.ACTION_REQUEST_IGNORE_BATTERY_OPTIMIZATIONS, Uri.parse("package:$packageName")))
            } catch (_: Exception) { }
        }
    }

    /** Dipanggil oleh papan pemuka untuk semak kesihatan app. */
    inner class Bridge {
        @JavascriptInterface
        fun batteryOk(): Boolean = (getSystemService(POWER_SERVICE) as PowerManager).isIgnoringBatteryOptimizations(packageName)

        @JavascriptInterface
        fun openBattery() {
            runOnUiThread {
                try {
                    startActivity(Intent(Settings.ACTION_REQUEST_IGNORE_BATTERY_OPTIMIZATIONS, Uri.parse("package:$packageName")))
                } catch (_: Exception) {
                    try { startActivity(Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS, Uri.parse("package:$packageName"))) } catch (_: Exception) { }
                }
            }
        }

        @JavascriptInterface
        fun openAppSettings() {
            runOnUiThread {
                try { startActivity(Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS, Uri.parse("package:$packageName"))) } catch (_: Exception) { }
            }
        }

        @JavascriptInterface
        fun version(): String = try { packageManager.getPackageInfo(packageName, 0).versionName ?: "" } catch (_: Exception) { "" }
    }

    override fun onResume() {
        super.onResume()
        BotService.start(this)
    }
}
