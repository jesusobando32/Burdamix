package app.burdamix

import android.Manifest
import android.annotation.SuppressLint
import android.app.Activity
import android.content.Intent
import android.content.pm.ApplicationInfo
import android.content.pm.PackageManager
import android.graphics.Color
import android.media.AudioDeviceCallback
import android.media.AudioDeviceInfo
import android.media.AudioManager
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.os.Environment
import android.os.Handler
import android.os.Looper
import android.provider.DocumentsContract
import android.util.Log
import android.view.HapticFeedbackConstants
import android.view.View
import android.webkit.ConsoleMessage
import android.webkit.JavascriptInterface
import android.webkit.PermissionRequest
import android.webkit.ValueCallback
import android.webkit.WebChromeClient
import android.webkit.WebResourceRequest
import android.webkit.WebResourceResponse
import android.webkit.WebSettings
import android.webkit.WebView
import android.webkit.WebViewClient
import android.widget.Toast
import androidx.webkit.WebViewAssetLoader
import com.chaquo.python.PyObject
import com.chaquo.python.Python
import com.yausername.ffmpeg.FFmpeg
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.util.concurrent.CompletableFuture
import java.util.concurrent.CompletionException
import java.util.concurrent.Executors
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicBoolean

/**
 * The window of Burdamix: a WebView showing `gui/web` (assets) backed by Python (Chaquopy) and
 * the independent [PlaybackService] (Media3 MediaLibraryService).
 * Heavy engine initialization runs off the UI thread to prevent startup ANRs, while supporting
 * Spotify Share intents (ACTION_SEND), subtle haptics, battery settings shortcut, QR camera,
 * KeepAliveService, notifications, and Music/Burdamix storage.
 */
class WebActivity : Activity() {
    private lateinit var web: WebView
    @Volatile private var host: PyObject? = null
    @Volatile private var hostReady = CompletableFuture<PyObject>()
    private val bridgePool = Executors.newFixedThreadPool(4)
    private val initPool = Executors.newSingleThreadExecutor()
    private var fileChooser: ValueCallback<Array<Uri>>? = null
    private var pendingCamera: PermissionRequest? = null
    @Volatile private var waitingStorage = false
    @Volatile private var hadReadAudioPermission = false
    @Volatile private var hadAllFilesAccess = false
    private val pendingPermissionsRefresh = AtomicBoolean(false)
    @Volatile private var uiVisible = false
    @Volatile private var pageLoaded = false
    @Volatile private var pendingSharedText: String? = null
    @Volatile private var pendingShortcut: String? = null
    private var audioDeviceCallback: AudioDeviceCallback? = null

    @SuppressLint("SetJavaScriptEnabled")
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        if (applicationInfo.flags and ApplicationInfo.FLAG_DEBUGGABLE != 0) {
            WebView.setWebContentsDebuggingEnabled(true)
        }
        Platform.init(applicationContext)
        captureSharedIntent(intent)

        startPythonHost(hostReady)

        hadReadAudioPermission = Storage.hasReadAudioPermission(applicationContext)
        hadAllFilesAccess = Storage.hasAllFilesAccess() || Storage.canWriteDirectly(Storage.publicMusicDir())
        requestRuntimePermissionsIfNeeded()

        val assets = WebViewAssetLoader.Builder()
            .addPathHandler("/assets/", WebViewAssetLoader.AssetsPathHandler(this))
            .build()

        web = WebView(this).apply {
            setBackgroundColor(Color.parseColor("#0E110F"))
            settings.javaScriptEnabled = true
            settings.domStorageEnabled = true
            settings.allowFileAccess = false
            settings.allowContentAccess = false
            settings.mediaPlaybackRequiresUserGesture = false
            settings.cacheMode = WebSettings.LOAD_DEFAULT
            settings.useWideViewPort = true
            isVerticalScrollBarEnabled = false
            isHorizontalScrollBarEnabled = false
            overScrollMode = View.OVER_SCROLL_NEVER
            webViewClient = object : WebViewClient() {
                override fun shouldInterceptRequest(view: WebView, request: WebResourceRequest): WebResourceResponse? =
                    assets.shouldInterceptRequest(request.url)

                override fun shouldOverrideUrlLoading(view: WebView, request: WebResourceRequest): Boolean {
                    if (request.url.host == WebViewAssetLoader.DEFAULT_DOMAIN) return false
                    val scheme = request.url.scheme?.lowercase()
                    if (scheme != "https" && scheme != "http") {
                        Log.w("BurdamixWeb", "Blocked unsafe URL scheme: $scheme")
                        return true
                    }
                    runCatching { startActivity(Intent(Intent.ACTION_VIEW, request.url)) }
                    return true
                }

                override fun onPageFinished(view: WebView, url: String?) {
                    super.onPageFinished(view, url)
                    pageLoaded = true
                    deliverPendingShare()
                }
            }
            webChromeClient = object : WebChromeClient() {
                override fun onConsoleMessage(message: ConsoleMessage): Boolean {
                    Log.i("BurdamixWeb", "${message.messageLevel()} ${message.sourceId()}:${message.lineNumber()} ${message.message()}")
                    return true
                }

                override fun onPermissionRequest(request: PermissionRequest) {
                    runOnUiThread {
                        val camera = request.resources.filter { it == PermissionRequest.RESOURCE_VIDEO_CAPTURE }
                        if (request.origin?.host != WebViewAssetLoader.DEFAULT_DOMAIN || camera.isEmpty()) {
                            request.deny()
                        } else if (checkSelfPermission(Manifest.permission.CAMERA) == PackageManager.PERMISSION_GRANTED) {
                            request.grant(camera.toTypedArray())
                        } else {
                            pendingCamera?.deny()
                            pendingCamera = request
                            requestPermissions(arrayOf(Manifest.permission.CAMERA), REQUEST_CAMERA)
                        }
                    }
                }

                override fun onPermissionRequestCanceled(request: PermissionRequest) {
                    if (pendingCamera === request) pendingCamera = null
                }

                override fun onShowFileChooser(view: WebView, callback: ValueCallback<Array<Uri>>, params: FileChooserParams): Boolean {
                    fileChooser?.onReceiveValue(null)
                    fileChooser = callback
                    return try {
                        @Suppress("DEPRECATION")
                        startActivityForResult(params.createIntent(), REQUEST_FILE)
                        true
                    } catch (_: Exception) {
                        fileChooser = null
                        callback.onReceiveValue(null)
                        false
                    }
                }
            }
            addJavascriptInterface(Bridge(), "BurdamixAndroid")
        }
        setContentView(web)
        web.loadUrl("https://${WebViewAssetLoader.DEFAULT_DOMAIN}/assets/index.html")
        registerAudioDeviceWatcher()
    }

    private fun registerAudioDeviceWatcher() {
        val am = getSystemService(AudioManager::class.java) ?: return
        val cb = object : AudioDeviceCallback() {
            override fun onAudioDevicesAdded(addedDevices: Array<out AudioDeviceInfo>?) = notifyAudioOutput()
            override fun onAudioDevicesRemoved(removedDevices: Array<out AudioDeviceInfo>?) = notifyAudioOutput()
        }
        audioDeviceCallback = cb
        am.registerAudioDeviceCallback(cb, Handler(Looper.getMainLooper()))
    }

    private fun notifyAudioOutput() {
        if (!pageLoaded || !::web.isInitialized || isDestroyed) return
        val outJson = Platform.currentAudioOutput()
        web.evaluateJavascript("window.__burdamixAudioOutput && window.__burdamixAudioOutput(${JSONObject.quote(outJson)})", null)
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        setIntent(intent)
        captureSharedIntent(intent)
        deliverPendingShare()
    }

    private fun captureSharedIntent(intent: Intent?) {
        if (intent?.action == Intent.ACTION_SEND) {
            val shared = intent.getStringExtra(Intent.EXTRA_TEXT)?.trim()
            if (!shared.isNullOrEmpty()) {
                pendingSharedText = shared
            }
        } else if (intent?.action == "app.burdamix.ACTION_SHORTCUT") {
            val sc = intent.getStringExtra("shortcut")?.trim()
            if (!sc.isNullOrEmpty()) {
                pendingShortcut = sc
            }
        }
    }

    private fun deliverPendingShare() {
        if (!pageLoaded || !::web.isInitialized || isDestroyed) return
        val text = pendingSharedText
        if (text != null) {
            pendingSharedText = null
            runOnUiThread {
                if (!isDestroyed) {
                    web.evaluateJavascript(
                        "window.__burdamixSharedText && window.__burdamixSharedText(${JSONObject.quote(text)})",
                        null,
                    )
                }
            }
        }
        val sc = pendingShortcut
        if (sc != null) {
            pendingShortcut = null
            runOnUiThread {
                if (!isDestroyed) {
                    web.evaluateJavascript(
                        "window.__burdamixShortcut && window.__burdamixShortcut(${JSONObject.quote(sc)})",
                        null,
                    )
                }
            }
        }
    }

    private fun startPythonHost(targetFuture: CompletableFuture<PyObject>) {
        // Initialize Python backend & FFmpeg off the UI thread so cold start never triggers an ANR.
        initPool.execute {
            try {
                val pyHost = Python.getInstance().getModule("burdamix_host")
                val primaryMusic = Storage.primaryMusicDir(applicationContext)
                val old = Storage.privateMusic(this)
                val extraMusic = Storage.extraMusicDirs(applicationContext, primaryMusic)
                val ffmpegLibs = noBackupFilesDir.resolve("youtubedl-android/packages/ffmpeg/usr/lib").path
                val libPath = "${applicationInfo.nativeLibraryDir}:$ffmpegLibs"
                val ffmpegBin = "${applicationInfo.nativeLibraryDir}/libffmpeg.so"
                val extraJson = JSONArray(extraMusic.map { it.path }).toString()
                val appVer = runCatching { packageManager.getPackageInfo(packageName, 0).versionName ?: "" }.getOrElse { "" }
                pyHost.callAttr(
                    "start",
                    filesDir.path,
                    primaryMusic.path,
                    ffmpegBin,
                    libPath,
                    cacheDir.resolve("share").path,
                    old.path,
                    cacheDir.path,
                    extraJson,
                    appVer,
                )
                host = pyHost
                targetFuture.complete(pyHost)
            } catch (error: Throwable) {
                Log.e("Burdamix", "Failed to start Python host", error)
                targetFuture.completeExceptionally(error)
            }
            runCatching { FFmpeg.getInstance().init(application) }
                .onFailure { Log.w("Burdamix", "FFmpeg async init warning: ${it.message}") }
        }
    }

    private fun markPermissionsRefresh() {
        pendingPermissionsRefresh.set(true)
        if (pageLoaded && ::web.isInitialized && !isDestroyed) {
            runOnUiThread {
                if (::web.isInitialized && !isDestroyed) {
                    web.evaluateJavascript("window.__burdamixPermissionsGranted && window.__burdamixPermissionsGranted()", null)
                }
            }
        }
    }

    private fun deliverBridgeReady(pyHost: PyObject) {
        bridgePool.execute {
            val result = runCatching { pyHost.callAttr("methods").toString() }
            result.onSuccess { json ->
                runOnUiThread {
                    if (::web.isInitialized && !isDestroyed) {
                        web.evaluateJavascript("window.__burdamixBridgeReady && window.__burdamixBridgeReady(${JSONObject.quote(json)})", null)
                    }
                }
            }.onFailure { err ->
                deliverBridgeError(err.message ?: "Error al inicializar el puente de Python.")
            }
        }
    }

    private fun deliverBridgeError(message: String) {
        runOnUiThread {
            if (::web.isInitialized && !isDestroyed) {
                web.evaluateJavascript("window.__burdamixBridgeError && window.__burdamixBridgeError(${JSONObject.quote(message)})", null)
            }
        }
    }

    private fun syncMusicDirsToPython() {
        bridgePool.execute {
            runCatching {
                val primary = Storage.primaryMusicDir(applicationContext)
                val extraJson = JSONArray(Storage.extraMusicDirs(applicationContext, primary).map { it.path }).toString()
                awaitHost().callAttr("update_music_dirs", primary.path, extraJson)
            }
            markPermissionsRefresh()
        }
    }

    override fun onResume() {
        super.onResume()
        val nowAll = Storage.hasAllFilesAccess() || Storage.canWriteDirectly(Storage.publicMusicDir())
        if (nowAll && !hadAllFilesAccess) {
            hadAllFilesAccess = true
            syncMusicDirsToPython()
        } else if (!hadReadAudioPermission && Storage.hasReadAudioPermission(applicationContext)) {
            hadReadAudioPermission = true
            markPermissionsRefresh()
        }
        if (waitingStorage) {
            waitingStorage = false
            if (Storage.canWrite(Storage.sharedMusic())) {
                bridgePool.execute {
                    val res = runCatching { Storage.migrateLegacyToPublic(applicationContext) }
                        .getOrElse { emptyMap() }
                    val moved = res["migrated"] ?: 0
                    if (moved > 0) {
                        runOnUiThread {
                            if (!isDestroyed) {
                                Toast.makeText(
                                    this,
                                    "Se movieron $moved canciones a Música/Burdamix.",
                                    Toast.LENGTH_LONG
                                ).show()
                            }
                        }
                    }
                    syncMusicDirsToPython()
                }
            }
        }
    }

    override fun onStart() {
        super.onStart()
        uiVisible = true
        if (::web.isInitialized) web.onResume()
        PlaybackService.engineOrNull()?.setUiVisible(true)
        bridgePool.execute { runCatching { host?.callAttr("set_connect_active", true) } }
        PlaybackService.onStateListener = { stateJson ->
            if (uiVisible && !isDestroyed) {
                runOnUiThread {
                    if (!isDestroyed) {
                        web.evaluateJavascript("window.__burdamixNativeState && window.__burdamixNativeState(${JSONObject.quote(stateJson)})", null)
                    }
                }
            }
        }
        PlaybackService.onAction = { action ->
            if (!isDestroyed) {
                runOnUiThread {
                    if (!isDestroyed) {
                        web.evaluateJavascript("window.__burdamixMedia && window.__burdamixMedia(${JSONObject.quote(action)})", null)
                    }
                }
            }
        }
        PlaybackService.engineOrNull()?.let { eng ->
            val snap = eng.snapshotJson().toString()
            web.evaluateJavascript("window.__burdamixNativeState && window.__burdamixNativeState(${JSONObject.quote(snap)})", null)
        }
    }

    override fun onStop() {
        uiVisible = false
        PlaybackService.onStateListener = null
        PlaybackService.engineOrNull()?.setUiVisible(false)
        if (!PlaybackService.playing) {
            bridgePool.execute { runCatching { host?.callAttr("set_connect_active", false) } }
        }
        if (::web.isInitialized) web.onPause()
        super.onStop()
    }

    @Suppress("DEPRECATION")
    override fun onTrimMemory(level: Int) {
        super.onTrimMemory(level)
        if (level >= TRIM_MEMORY_RUNNING_LOW) {
            runOnUiThread {
                if (::web.isInitialized && !isDestroyed) {
                    runCatching { web.clearCache(false) }
                }
            }
            bridgePool.execute {
                runCatching { host?.callAttr("trim_memory") }
            }
        }
    }

    override fun onDestroy() {
        uiVisible = false
        PlaybackService.onStateListener = null
        PlaybackService.onAction = null
        audioDeviceCallback?.let { cb ->
            runCatching { getSystemService(AudioManager::class.java)?.unregisterAudioDeviceCallback(cb) }
        }
        audioDeviceCallback = null
        // IMPORTANT: Do NOT stop PlaybackService here so music keeps playing cleanly in the background.
        bridgePool.shutdownNow()
        initPool.shutdownNow()
        if (::web.isInitialized) web.destroy()
        super.onDestroy()
    }

    override fun onRequestPermissionsResult(requestCode: Int, permissions: Array<out String>, grantResults: IntArray) {
        super.onRequestPermissionsResult(requestCode, permissions, grantResults)
        if (requestCode == REQUEST_CAMERA) {
            val request = pendingCamera
            pendingCamera = null
            if (request != null) {
                if (grantResults.firstOrNull() == PackageManager.PERMISSION_GRANTED) {
                    request.grant(arrayOf(PermissionRequest.RESOURCE_VIDEO_CAPTURE))
                } else {
                    request.deny()
                }
            }
        }
        if (requestCode == REQUEST_STORAGE && waitingStorage) {
            waitingStorage = false
            if (Storage.canWrite(Storage.sharedMusic())) {
                bridgePool.execute {
                    runCatching { Storage.migrateLegacyToPublic(applicationContext) }
                    syncMusicDirsToPython()
                }
            } else if (grantResults.firstOrNull() == PackageManager.PERMISSION_GRANTED) {
                syncMusicDirsToPython()
            }
        }
        if (requestCode == REQUEST_BLUETOOTH && grantResults.firstOrNull() == PackageManager.PERMISSION_GRANTED) {
            notifyAudioOutput()
        }
        if (requestCode == REQUEST_PERMISSIONS && grantResults.any { it == PackageManager.PERMISSION_GRANTED }) {
            hadReadAudioPermission = Storage.hasReadAudioPermission(applicationContext)
            markPermissionsRefresh()
        }
    }

    private fun requestRuntimePermissionsIfNeeded() {
        val needed = mutableListOf<String>()
        if (Build.VERSION.SDK_INT >= 33 &&
            checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED
        ) {
            needed += Manifest.permission.POST_NOTIFICATIONS
        }
        if (Build.VERSION.SDK_INT >= 33) {
            if (checkSelfPermission(Manifest.permission.READ_MEDIA_AUDIO) != PackageManager.PERMISSION_GRANTED) {
                needed += Manifest.permission.READ_MEDIA_AUDIO
            }
        } else if (checkSelfPermission(Manifest.permission.READ_EXTERNAL_STORAGE) != PackageManager.PERMISSION_GRANTED) {
            needed += Manifest.permission.READ_EXTERNAL_STORAGE
        }
        if (needed.isNotEmpty()) {
            requestPermissions(needed.toTypedArray(), REQUEST_PERMISSIONS)
        }
    }

    @Deprecated("The page decides what back means")
    override fun onBackPressed() {
        if (!::web.isInitialized) { finish(); return }
        web.evaluateJavascript("(function(){ return !!(window.burdamixBack && window.burdamixBack()); })()") { consumed ->
            if (consumed != "true") {
                if (PlaybackService.playing) moveTaskToBack(true) else finish()
            }
        }
    }

    @Deprecated("The file picker of the page")
    override fun onActivityResult(requestCode: Int, resultCode: Int, data: Intent?) {
        if (requestCode == REQUEST_FILE) {
            fileChooser?.onReceiveValue(WebChromeClient.FileChooserParams.parseResult(resultCode, data))
            fileChooser = null
            return
        }
        if (requestCode == REQUEST_FOLDER && resultCode == RESULT_OK) {
            val uri = data?.data
            if (uri != null && ::web.isInitialized && !isDestroyed) {
                runCatching { contentResolver.takePersistableUriPermission(uri, Intent.FLAG_GRANT_READ_URI_PERMISSION) }
                val docId = runCatching { DocumentsContract.getTreeDocumentId(uri) }.getOrNull().orEmpty()
                val folderPath = when {
                    docId.startsWith("primary:") -> {
                        val rel = docId.removePrefix("primary:").trim('/')
                        val base = Environment.getExternalStorageDirectory().path
                        if (rel.isEmpty()) base else "$base/$rel"
                    }
                    docId.contains(':') -> {
                        val idx = docId.indexOf(':')
                        val vol = docId.substring(0, idx)
                        val rel = docId.substring(idx + 1).trim('/')
                        val mount = File("/storage/$vol")
                        if (vol.isNotEmpty() && mount.isDirectory) {
                            if (rel.isEmpty()) mount.path else "${mount.path}/$rel"
                        } else null
                    }
                    else -> null
                }
                if (folderPath != null) {
                    if (!Storage.hasReadAudioPermission(applicationContext)) {
                        requestRuntimePermissionsIfNeeded()
                    }
                    runOnUiThread {
                        if (!isDestroyed) {
                            web.evaluateJavascript("window.__burdamixFolderPicked && window.__burdamixFolderPicked(${JSONObject.quote(folderPath)})", null)
                        }
                    }
                } else {
                    val msg = "Android no dejó leer esa carpeta. Elige una subcarpeta dentro de Música (por ejemplo Música/Burdamix)."
                    runOnUiThread {
                        if (!isDestroyed) {
                            web.evaluateJavascript("window.__burdamixFolderPickError && window.__burdamixFolderPickError(${JSONObject.quote(msg)})", null)
                        }
                    }
                }
            }
            return
        }
        @Suppress("DEPRECATION")
        super.onActivityResult(requestCode, resultCode, data)
    }

    private fun awaitHost(): PyObject = host ?: hostReady.get(90, TimeUnit.SECONDS)

    private companion object {
        const val REQUEST_FILE = 41
        const val REQUEST_PERMISSIONS = 42
        const val REQUEST_STORAGE = 43
        const val REQUEST_CAMERA = 44
        const val REQUEST_BLUETOOTH = 45
        const val REQUEST_FOLDER = 46
        const val PREF_PRIVATE = "private_music"
    }

    private inner class Bridge {
        @JavascriptInterface
        fun methods(): String = awaitHost().callAttr("methods").toString()

        @JavascriptInterface
        fun initBridge() {
            val readyHost = host
            if (readyHost != null) {
                deliverBridgeReady(readyHost)
                return
            }
            var future = hostReady
            if (future.isCompletedExceptionally) {
                future = CompletableFuture<PyObject>()
                hostReady = future
                startPythonHost(future)
            }
            future.whenComplete { pyHost, err ->
                if (pyHost != null && err == null) {
                    deliverBridgeReady(pyHost)
                } else {
                    val cause = (err as? CompletionException)?.cause ?: err
                    deliverBridgeError(cause?.message ?: "Error interno al arrancar Python.")
                }
            }
        }

        @JavascriptInterface
        fun consumePermissionsRefresh(): Boolean = pendingPermissionsRefresh.getAndSet(false)

        @JavascriptInterface
        fun media(json: String) = PlaybackService.update(applicationContext, json)

        @JavascriptInterface
        fun notificationsEnabled(): Boolean = Platform.notificationsEnabled()

        @JavascriptInterface
        fun openNotificationSettings(): Boolean = Platform.openNotificationSettings()

        @JavascriptInterface
        fun isOnWifi(): Boolean = Platform.isOnWifi()

        @JavascriptInterface
        fun currentAudioOutput(): String = Platform.currentAudioOutput()

        @JavascriptInterface
        fun openAudioOutputSwitcher(): Boolean = Platform.openAudioOutputSwitcher()

        @JavascriptInterface
        fun hasBluetoothPermission(): Boolean =
            Build.VERSION.SDK_INT < 31 || checkSelfPermission(Manifest.permission.BLUETOOTH_CONNECT) == PackageManager.PERMISSION_GRANTED

        @JavascriptInterface
        fun requestBluetoothPermission() = runOnUiThread {
            if (Build.VERSION.SDK_INT >= 31 &&
                checkSelfPermission(Manifest.permission.BLUETOOTH_CONNECT) != PackageManager.PERMISSION_GRANTED
            ) {
                requestPermissions(arrayOf(Manifest.permission.BLUETOOTH_CONNECT), REQUEST_BLUETOOTH)
            }
        }

        @JavascriptInterface
        fun pickExternalFolder() = runOnUiThread {
            runCatching {
                val intent = Intent(Intent.ACTION_OPEN_DOCUMENT_TREE).apply {
                    addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION or Intent.FLAG_GRANT_PERSISTABLE_URI_PERMISSION)
                    if (Build.VERSION.SDK_INT >= 26) {
                        putExtra(
                            DocumentsContract.EXTRA_INITIAL_URI,
                            DocumentsContract.buildDocumentUri("com.android.externalstorage.documents", "primary:Music"),
                        )
                    }
                }
                @Suppress("DEPRECATION")
                startActivityForResult(intent, REQUEST_FOLDER)
            }
        }

        @JavascriptInterface
        fun isBatteryOptimized(): Boolean = !Platform.isIgnoringBatteryOptimizations()

        @JavascriptInterface
        fun openBatterySettings(): Boolean = Platform.openBatterySettings()

        @JavascriptInterface
        fun haptic(kind: String) {
            runOnUiThread {
                if (!::web.isInitialized || isDestroyed) return@runOnUiThread
                val code = when (kind) {
                    "confirm" -> if (Build.VERSION.SDK_INT >= 30) HapticFeedbackConstants.CONFIRM else HapticFeedbackConstants.CONTEXT_CLICK
                    "heavy" -> HapticFeedbackConstants.LONG_PRESS
                    else -> HapticFeedbackConstants.CLOCK_TICK
                }
                web.performHapticFeedback(code)
            }
        }

        @JavascriptInterface
        fun requestStorageAccess() = runOnUiThread {
            getSharedPreferences("burdamix", MODE_PRIVATE).edit().remove(PREF_PRIVATE).apply()
            waitingStorage = true
            Storage.requestAccess(this@WebActivity, REQUEST_STORAGE)
        }

        @JavascriptInterface
        fun keepAlive(on: Boolean, text: String) = KeepAliveService.set(applicationContext, on, text)

        @JavascriptInterface
        fun nativePlayerAvailable(): Boolean = true

        @JavascriptInterface
        fun nativePlayerState(): String = PlaybackService.latestStateJson

        @JavascriptInterface
        fun nativePlayerDiagnostics(): String = PlaybackService.latestDiagnosticsJson

        @JavascriptInterface
        fun nativePlayerLoadQueue(
            idsJson: String,
            startIndex: Int,
            autoPlay: Boolean,
            startPosMs: Long,
            shuffle: Boolean,
            repeat: String,
        ) {
            bridgePool.execute {
                val resolvedJson = runCatching { awaitHost().callAttr("resolve_tracks", idsJson).toString() }.getOrElse { "[]" }
                val arr = runCatching { JSONArray(resolvedJson) }.getOrElse { JSONArray() }
                val tracks = buildList {
                    for (i in 0 until arr.length()) {
                        val obj = arr.optJSONObject(i) ?: continue
                        val path = obj.optString("path")
                        if (path.isBlank()) continue
                        add(
                            NativeAudioEngine.NativeTrack(
                                id = obj.optString("id"),
                                path = path,
                                title = obj.optString("title"),
                                artist = obj.optString("artist"),
                                album = obj.optString("album"),
                                durationSec = obj.optInt("duration", 0),
                                coverUrl = obj.optString("cover_url"),
                            )
                        )
                    }
                }
                PlaybackService.ensureStarted(applicationContext) { engine ->
                    engine.loadQueue(tracks, startIndex, autoPlay, startPosMs, shuffle, repeat)
                }
            }
        }

        @JavascriptInterface
        fun nativePlayerUpdateOrder(idsJson: String, newPos: Int) {
            bridgePool.execute {
                val resolvedJson = runCatching { awaitHost().callAttr("resolve_tracks", idsJson).toString() }.getOrElse { "[]" }
                val arr = runCatching { JSONArray(resolvedJson) }.getOrElse { JSONArray() }
                val tracks = buildList {
                    for (i in 0 until arr.length()) {
                        val obj = arr.optJSONObject(i) ?: continue
                        val path = obj.optString("path")
                        if (path.isBlank()) continue
                        add(
                            NativeAudioEngine.NativeTrack(
                                id = obj.optString("id"),
                                path = path,
                                title = obj.optString("title"),
                                artist = obj.optString("artist"),
                                album = obj.optString("album"),
                                durationSec = obj.optInt("duration", 0),
                                coverUrl = obj.optString("cover_url"),
                            )
                        )
                    }
                }
                PlaybackService.engineOrNull()?.updateQueueOrder(tracks, newPos)
            }
        }

        @JavascriptInterface
        fun nativePlayerCommand(cmd: String, argJson: String) {
            val payload = runCatching { if (argJson.isBlank()) JSONObject() else JSONObject(argJson) }.getOrElse { JSONObject() }
            if (cmd == "release") {
                val ids = payload.optJSONArray("ids")
                val set = buildSet {
                    if (ids != null) for (i in 0 until ids.length()) add(ids.optString(i))
                }
                PlaybackService.engineOrNull()?.releaseIfLoaded(set)
                return
            }
            PlaybackService.ensureStarted(applicationContext) { engine ->
                when (cmd) {
                    "play" -> engine.play()
                    "pause" -> engine.pause(fromUser = true)
                    "toggle" -> engine.toggle()
                    "next" -> engine.next(fromUser = true)
                    "previous" -> engine.previous()
                    "jump" -> engine.jumpTo(payload.optInt("index", 0), payload.optInt("fade", 0))
                    "seek" -> engine.seekTo(payload.optLong("positionMs", 0L))
                    "repeat" -> engine.setRepeat(payload.optString("mode", "off"))
                    "shuffle" -> engine.setShuffle(payload.optBoolean("enabled", false))
                    "liked" -> engine.setLiked(payload.optBoolean("liked", false))
                    "normalize" -> engine.setNormalization(
                        payload.optBoolean("on", false),
                        payload.optDouble("gainDb", 0.0).toFloat(),
                    )
                    "volume" -> engine.setVolume(
                        payload.optDouble("volume", 0.8).toFloat(),
                        payload.optBoolean("muted", false),
                        payload.optDouble("fade", 1.0).toFloat(),
                    )
                    "crossfade" -> engine.setCrossfade(payload.optInt("seconds", 0))
                    "eq" -> {
                        val on = payload.optBoolean("on", true)
                        val arr = payload.optJSONArray("bands")
                        val bands = FloatArray(10) { i -> arr?.optDouble(i, 0.0)?.toFloat() ?: 0f }
                        engine.setEqualizer(on, bands)
                    }
                }
            }
        }

        @JavascriptInterface
        fun storageStatus(): String = JSONObject().apply {
            val pub = Storage.publicMusicDir()
            val legacy = Storage.legacyMusicDir(applicationContext)
            put("publicDir", pub.path)
            put("legacyDir", legacy.path)
            put("publicWritable", Storage.canWriteDirectly(pub))
            put("hasReadPermission", Storage.hasReadAudioPermission(applicationContext))
            put("legacyCount", Storage.countLegacyAudio(applicationContext))
        }.toString()

        @JavascriptInterface
        fun storageMigrate(): String = JSONObject().apply {
            val res = runCatching { Storage.migrateLegacyToPublic(applicationContext) }
                .getOrElse { mapOf("migrated" to 0, "skipped" to 0, "failed" to 1) }
            put("ok", (res["failed"] ?: 0) == 0)
            put("migrated", res["migrated"] ?: 0)
            put("skipped", res["skipped"] ?: 0)
            put("failed", res["failed"] ?: 0)
        }.toString()

        @JavascriptInterface
        fun clipboardText(): String = Platform.clipboardText()

        @JavascriptInterface
        fun copyText(text: String): Boolean = Platform.copyText(text)

        @JavascriptInterface
        fun shareText(text: String, title: String): Boolean = Platform.shareText(text, title)

        @JavascriptInterface
        fun shareFile(path: String, mime: String, title: String): Boolean = Platform.shareFile(path, mime, title)

        @JavascriptInterface
        fun call(id: String, name: String, argsJson: String) {
            bridgePool.execute {
                val envelope = try {
                    awaitHost().callAttr("call", name, argsJson).toString()
                } catch (error: Throwable) {
                    Log.e("Burdamix", "call $name failed", error)
                    JSONObject().put("ok", false)
                        .put("error", JSONObject().put("name", error.javaClass.simpleName).put("message", error.message ?: ""))
                        .toString()
                }
                val script = "window.__burdamixReply(${JSONObject.quote(id)}, ${JSONObject.quote(envelope)})"
                runOnUiThread { if (!isDestroyed) web.evaluateJavascript(script, null) }
            }
        }
    }
}
