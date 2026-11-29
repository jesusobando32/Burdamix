package app.burdamix

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.widget.Toast
import androidx.media3.common.MediaItem
import androidx.media3.common.MediaMetadata
import androidx.media3.common.Player
import androidx.media3.common.util.UnstableApi
import androidx.media3.session.CommandButton
import androidx.media3.session.DefaultMediaNotificationProvider
import androidx.media3.session.LibraryResult
import androidx.media3.session.MediaLibraryService
import androidx.media3.session.MediaSession
import androidx.media3.session.SessionCommand
import androidx.media3.session.SessionResult
import com.chaquo.python.Python
import com.google.common.collect.ImmutableList
import com.google.common.util.concurrent.Futures
import com.google.common.util.concurrent.ListenableFuture
import com.google.common.util.concurrent.SettableFuture
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.util.concurrent.Executors

/**
 * Independent Media3 foreground MediaLibraryService for Burdamix audio playback.
 * Provides background playback, gapless pre-queueing, notification & lock-screen custom buttons
 * (Shuffle + Like), and Android Auto library browsing & search without a home-screen widget.
 */
@UnstableApi
class PlaybackService : MediaLibraryService() {
    private val main = Handler(Looper.getMainLooper())
    private val ioPool = Executors.newSingleThreadExecutor()
    private var mediaLibrarySession: MediaLibrarySession? = null
    private lateinit var engine: NativeAudioEngine

    override fun onCreate() {
        super.onCreate()
        instance = this
        setMediaNotificationProvider(
            DefaultMediaNotificationProvider.Builder(this)
                .build()
                .apply { setSmallIcon(R.drawable.ic_stat_burdamix) }
        )
        engine = NativeAudioEngine(
            context = applicationContext,
            onStateChanged = { json ->
                playing = json.optBoolean("playing", false)
                latestStateJson = json.toString()
                latestDiagnosticsJson = engine.diagnosticsJson().toString()
                onStateListener?.invoke(latestStateJson)
            },
            onTrackChanged = { track ->
                if (track != null && !playing) {
                    playing = engine.activePlayer.isPlaying
                }
                if (track != null) {
                    syncLikedFromHost(track.id)
                }
            },
            onActivePlayerChanged = { active ->
                mediaLibrarySession?.setPlayer(active)
            },
            onTrackMetadataUpdated = {
                main.post { refreshCustomLayout() }
            },
        )
        val openApp = PendingIntent.getActivity(
            this,
            0,
            Intent(this, WebActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP or Intent.FLAG_ACTIVITY_CLEAR_TOP),
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
        )
        val session = MediaLibrarySession.Builder(this, engine.sessionPlayer(), LibraryCallback())
            .setSessionActivity(openApp)
            .setCustomLayout(buildCustomLayout())
            .build()
        mediaLibrarySession = session
        addSession(session)
        drainPending()
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        if (intent?.getBooleanExtra(EXTRA_MUST_FOREGROUND, false) == true && !playing) {
            runCatching {
                val nm = getSystemService(NotificationManager::class.java)
                nm.createNotificationChannel(
                    NotificationChannel(FALLBACK_CHANNEL, "Reproducción", NotificationManager.IMPORTANCE_LOW)
                )
                val open = PendingIntent.getActivity(
                    this, 0,
                    Intent(this, WebActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP or Intent.FLAG_ACTIVITY_CLEAR_TOP),
                    PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
                )
                val n = Notification.Builder(this, FALLBACK_CHANNEL)
                    .setSmallIcon(R.drawable.ic_stat_burdamix)
                    .setContentTitle("Burdamix")
                    .setContentText("Reproductor listo")
                    .setContentIntent(open)
                    .setShowWhen(false)
                    .build()
                if (Build.VERSION.SDK_INT >= 29) startForeground(FALLBACK_NOTIF_ID, n, ServiceInfo.FOREGROUND_SERVICE_TYPE_MEDIA_PLAYBACK)
                else startForeground(FALLBACK_NOTIF_ID, n)
            }
        }
        return super.onStartCommand(intent, flags, startId)
    }

    override fun onGetSession(controllerInfo: MediaSession.ControllerInfo): MediaLibrarySession? = mediaLibrarySession

    override fun onTaskRemoved(rootIntent: Intent?) {
        val player = mediaLibrarySession?.player
        if (player == null || !player.playWhenReady || player.mediaItemCount == 0 || player.playbackState == Player.STATE_ENDED) {
            stopSelf()
        }
    }

    override fun onDestroy() {
        ioPool.shutdownNow()
        mediaLibrarySession?.run {
            release()
            mediaLibrarySession = null
        }
        if (::engine.isInitialized) engine.release()
        if (instance === this) instance = null
        playing = false
        super.onDestroy()
    }

    fun refreshCustomLayout() {
        val session = mediaLibrarySession ?: return
        val layout = buildCustomLayout()
        session.setCustomLayout(layout)
    }

    private fun buildCustomLayout(): ImmutableList<CommandButton> {
        val shuffleOn = ::engine.isInitialized && engine.isShuffleEnabled()
        val likedOn = ::engine.isInitialized && engine.isLiked()
        val shuffleBtn = CommandButton.Builder()
            .setDisplayName(if (shuffleOn) "Aleatorio activado" else "Aleatorio desactivado")
            .setIconResId(if (shuffleOn) R.drawable.ic_shuffle_on else R.drawable.ic_shuffle_off)
            .setSessionCommand(SessionCommand(CUSTOM_ACTION_SHUFFLE, Bundle.EMPTY))
            .build()
        val likeBtn = CommandButton.Builder()
            .setDisplayName(if (likedOn) "Quitar de Me gusta" else "Me gusta")
            .setIconResId(if (likedOn) R.drawable.ic_heart_on else R.drawable.ic_heart_off)
            .setSessionCommand(SessionCommand(CUSTOM_ACTION_LIKE, Bundle.EMPTY))
            .build()
        return ImmutableList.of(shuffleBtn, likeBtn)
    }

    private fun syncLikedFromHost(trackId: String) {
        ioPool.execute {
            val liked = runCatching {
                Python.getInstance().getModule("burdamix_host").callAttr("is_liked", trackId).toBoolean()
            }.getOrDefault(false)
            main.post {
                if (::engine.isInitialized && engine.currentTrack()?.id == trackId) {
                    engine.setLiked(liked)
                    refreshCustomLayout()
                }
            }
        }
    }

    private inner class LibraryCallback : MediaLibrarySession.Callback {
        override fun onConnect(
            session: MediaSession,
            controller: MediaSession.ControllerInfo,
        ): MediaSession.ConnectionResult {
            val cmds = MediaSession.ConnectionResult.DEFAULT_SESSION_AND_LIBRARY_COMMANDS.buildUpon()
                .add(SessionCommand(CUSTOM_ACTION_SHUFFLE, Bundle.EMPTY))
                .add(SessionCommand(CUSTOM_ACTION_LIKE, Bundle.EMPTY))
                .build()
            return MediaSession.ConnectionResult.AcceptedResultBuilder(session)
                .setAvailableSessionCommands(cmds)
                .setCustomLayout(buildCustomLayout())
                .build()
        }

        override fun onCustomCommand(
            session: MediaSession,
            controller: MediaSession.ControllerInfo,
            customCommand: SessionCommand,
            args: Bundle,
        ): ListenableFuture<SessionResult> {
            when (customCommand.customAction) {
                CUSTOM_ACTION_SHUFFLE -> {
                    val nowOn = engine.toggleShuffle()
                    refreshCustomLayout()
                    onAction?.invoke("shuffle")
                    main.post {
                        Toast.makeText(
                            this@PlaybackService,
                            if (nowOn) "Aleatorio activado" else "Aleatorio desactivado",
                            Toast.LENGTH_SHORT,
                        ).show()
                    }
                    return Futures.immediateFuture(SessionResult(SessionResult.RESULT_SUCCESS))
                }
                CUSTOM_ACTION_LIKE -> {
                    val track = engine.currentTrack()
                        ?: return Futures.immediateFuture(SessionResult(SessionResult.RESULT_ERROR_INVALID_STATE))
                    ioPool.execute {
                        val newLiked = runCatching {
                            Python.getInstance().getModule("burdamix_host").callAttr("toggle_like", track.id).toBoolean()
                        }.getOrDefault(!engine.isLiked())
                        main.post {
                            engine.setLiked(newLiked)
                            refreshCustomLayout()
                            onAction?.invoke("like")
                            Toast.makeText(
                                this@PlaybackService,
                                if (newLiked) "Añadida a Me gusta" else "Quitada de Me gusta",
                                Toast.LENGTH_SHORT,
                            ).show()
                        }
                    }
                    return Futures.immediateFuture(SessionResult(SessionResult.RESULT_SUCCESS))
                }
            }
            return super.onCustomCommand(session, controller, customCommand, args)
        }

        override fun onGetLibraryRoot(
            session: MediaLibrarySession,
            browser: MediaSession.ControllerInfo,
            params: LibraryParams?,
        ): ListenableFuture<LibraryResult<MediaItem>> {
            val root = MediaItem.Builder()
                .setMediaId("root")
                .setMediaMetadata(
                    MediaMetadata.Builder()
                        .setTitle("Burdamix")
                        .setIsBrowsable(true)
                        .setIsPlayable(false)
                        .setMediaType(MediaMetadata.MEDIA_TYPE_FOLDER_MIXED)
                        .build()
                )
                .build()
            return Futures.immediateFuture(LibraryResult.ofItem(root, params))
        }

        override fun onGetChildren(
            session: MediaLibrarySession,
            browser: MediaSession.ControllerInfo,
            parentId: String,
            page: Int,
            pageSize: Int,
            params: LibraryParams?,
        ): ListenableFuture<LibraryResult<ImmutableList<MediaItem>>> {
            val future = SettableFuture.create<LibraryResult<ImmutableList<MediaItem>>>()
            ioPool.execute {
                val items = runCatching {
                    val raw = Python.getInstance().getModule("burdamix_host").callAttr("auto_children", parentId).toString()
                    parseAutoItems(raw)
                }.getOrElse { emptyList() }
                val from = (page * pageSize).coerceAtMost(items.size)
                val to = (from + pageSize).coerceAtMost(items.size)
                future.set(LibraryResult.ofItemList(ImmutableList.copyOf(items.subList(from, to)), params))
            }
            return future
        }

        override fun onGetItem(
            session: MediaLibrarySession,
            browser: MediaSession.ControllerInfo,
            mediaId: String,
        ): ListenableFuture<LibraryResult<MediaItem>> {
            val future = SettableFuture.create<LibraryResult<MediaItem>>()
            ioPool.execute {
                val found = runCatching {
                    val raw = Python.getInstance().getModule("burdamix_host").callAttr("auto_children", mediaId).toString()
                    parseAutoItems(raw).firstOrNull()
                }.getOrNull()
                if (found != null) future.set(LibraryResult.ofItem(found, null))
                else future.set(LibraryResult.ofError(LibraryResult.RESULT_ERROR_BAD_VALUE))
            }
            return future
        }

        override fun onSearch(
            session: MediaLibrarySession,
            browser: MediaSession.ControllerInfo,
            query: String,
            params: LibraryParams?,
        ): ListenableFuture<LibraryResult<Void>> {
            ioPool.execute {
                val count = runCatching {
                    val raw = Python.getInstance().getModule("burdamix_host").callAttr("auto_search", query).toString()
                    JSONArray(raw).length()
                }.getOrDefault(0)
                session.notifySearchResultChanged(browser, query, count, params)
            }
            return Futures.immediateFuture(LibraryResult.ofVoid())
        }

        override fun onGetSearchResult(
            session: MediaLibrarySession,
            browser: MediaSession.ControllerInfo,
            query: String,
            page: Int,
            pageSize: Int,
            params: LibraryParams?,
        ): ListenableFuture<LibraryResult<ImmutableList<MediaItem>>> {
            val future = SettableFuture.create<LibraryResult<ImmutableList<MediaItem>>>()
            ioPool.execute {
                val items = runCatching {
                    val raw = Python.getInstance().getModule("burdamix_host").callAttr("auto_search", query).toString()
                    parseAutoItems(raw)
                }.getOrElse { emptyList() }
                val from = (page * pageSize).coerceAtMost(items.size)
                val to = (from + pageSize).coerceAtMost(items.size)
                future.set(LibraryResult.ofItemList(ImmutableList.copyOf(items.subList(from, to)), params))
            }
            return future
        }

        override fun onAddMediaItems(
            mediaSession: MediaSession,
            controller: MediaSession.ControllerInfo,
            mediaItems: MutableList<MediaItem>,
        ): ListenableFuture<MutableList<MediaItem>> {
            val future = SettableFuture.create<MutableList<MediaItem>>()
            ioPool.execute {
                val ids = JSONArray(mediaItems.map { it.mediaId }).toString()
                val raw = runCatching {
                    Python.getInstance().getModule("burdamix_host").callAttr("resolve_tracks", ids).toString()
                }.getOrElse { "[]" }
                val arr = runCatching { JSONArray(raw) }.getOrElse { JSONArray() }
                val tracks = buildList {
                    for (i in 0 until arr.length()) {
                        val o = arr.optJSONObject(i) ?: continue
                        val path = o.optString("path")
                        if (path.isBlank()) continue
                        add(
                            NativeAudioEngine.NativeTrack(
                                id = o.optString("id"),
                                path = path,
                                title = o.optString("title"),
                                artist = o.optString("artist"),
                                album = o.optString("album"),
                                durationSec = o.optInt("duration", 0),
                                coverUrl = o.optString("cover_url"),
                            )
                        )
                    }
                }
                if (tracks.isNotEmpty() && controller.packageName != packageName) {
                    engine.loadQueue(tracks, 0, autoPlay = true, startPositionMs = 0L)
                }
                val resolved = tracks.mapNotNull { t ->
                    val f = File(t.path)
                    if (!f.isFile) null
                    else MediaItem.Builder()
                        .setMediaId(t.id)
                        .setUri(Uri.fromFile(f))
                        .setMediaMetadata(
                            MediaMetadata.Builder()
                                .setTitle(t.title)
                                .setArtist(t.artist)
                                .setAlbumTitle(t.album)
                                .build()
                        )
                        .build()
                }.toMutableList()
                future.set(resolved)
            }
            return future
        }
    }

    private fun parseAutoItems(rawJson: String): List<MediaItem> {
        val arr = runCatching { JSONArray(rawJson) }.getOrElse { JSONArray() }
        return buildList {
            for (i in 0 until arr.length()) {
                val o = arr.optJSONObject(i) ?: continue
                val browsable = o.optBoolean("browsable", false)
                val metaBuilder = MediaMetadata.Builder()
                    .setTitle(o.optString("title"))
                    .setArtist(o.optString("artist"))
                    .setAlbumTitle(o.optString("album"))
                    .setSubtitle(o.optString("subtitle"))
                    .setIsBrowsable(browsable)
                    .setIsPlayable(!browsable)
                    .setMediaType(if (browsable) MediaMetadata.MEDIA_TYPE_FOLDER_MIXED else MediaMetadata.MEDIA_TYPE_MUSIC)
                val coverUrl = o.optString("cover_url")
                if (coverUrl.isNotBlank()) metaBuilder.setArtworkUri(Uri.parse(coverUrl))
                val itemBuilder = MediaItem.Builder()
                    .setMediaId(o.optString("id"))
                    .setMediaMetadata(metaBuilder.build())
                val path = o.optString("path")
                if (!browsable && path.isNotBlank()) {
                    itemBuilder.setUri(Uri.fromFile(File(path)))
                }
                add(itemBuilder.build())
            }
        }
    }

    companion object {
        const val CUSTOM_ACTION_SHUFFLE = "app.burdamix.CUSTOM_SHUFFLE"
        const val CUSTOM_ACTION_LIKE = "app.burdamix.CUSTOM_LIKE"
        private const val EXTRA_MUST_FOREGROUND = "must_foreground"
        private const val FALLBACK_CHANNEL = "playback_ready"
        private const val FALLBACK_NOTIF_ID = 9

        @Volatile private var instance: PlaybackService? = null
        @Volatile var playing: Boolean = false
            private set
        @Volatile var latestStateJson: String = "{\"has\":false}"
            private set
        @Volatile var latestDiagnosticsJson: String = "{\"engine\":\"media3-exoplayer\",\"active\":false}"
            private set
        @Volatile var onStateListener: ((String) -> Unit)? = null
        @Volatile var onAction: ((String) -> Unit)? = null

        private val pendingActions = mutableListOf<(NativeAudioEngine) -> Unit>()

        fun ensureStarted(context: Context, action: ((NativeAudioEngine) -> Unit)? = null) {
            val running = instance
            if (running != null && running::engine.isInitialized) {
                action?.invoke(running.engine)
                return
            }
            if (action != null) {
                synchronized(pendingActions) {
                    pendingActions.add(action)
                }
            }
            val intent = Intent(context, PlaybackService::class.java)
            // Start without foreground-timeout obligation while WebActivity is visible;
            // MediaSessionService promotes cleanly when playWhenReady becomes true.
            runCatching { context.startService(intent) }
                .onFailure {
                    runCatching {
                        context.startForegroundService(Intent(intent).putExtra(EXTRA_MUST_FOREGROUND, true))
                    }
                }
            Handler(Looper.getMainLooper()).postDelayed({ drainPending() }, 120L)
        }

        private fun drainPending() {
            val running = instance ?: return
            if (!running::engine.isInitialized) return
            val copy: List<(NativeAudioEngine) -> Unit>
            synchronized(pendingActions) {
                copy = pendingActions.toList()
                pendingActions.clear()
            }
            copy.forEach { it(running.engine) }
        }

        fun engineOrNull(): NativeAudioEngine? = instance?.takeIf { it::engine.isInitialized }?.engine

        /** Legacy fallback hook if JS sends state when Media3 isn't active yet. */
        fun update(context: Context, json: String) {
            val parsed = runCatching { JSONObject(json) }.getOrNull() ?: return
            if (parsed.optBoolean("has", false)) {
                ensureStarted(context)
            }
        }

        fun stop(context: Context) {
            instance?.stopSelf() ?: context.stopService(Intent(context, PlaybackService::class.java))
        }
    }
}
