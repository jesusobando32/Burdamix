package app.burdamix

import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.os.Handler
import android.os.Looper
import androidx.media3.common.Player
import androidx.media3.common.util.UnstableApi
import androidx.media3.session.DefaultMediaNotificationProvider
import androidx.media3.session.MediaSession
import androidx.media3.session.MediaSessionService
import org.json.JSONObject

/**
 * Independent Media3 foreground service for Burdamix audio playback.
 * Owns [NativeAudioEngine] and [MediaSession] so audio playback, lock screen controls,
 * notification actions, audio focus, and Bluetooth/headset events survive Activity lifecycle
 * changes, screen-off states, and WebView suspension.
 */
@UnstableApi
class PlaybackService : MediaSessionService() {
    private val main = Handler(Looper.getMainLooper())
    private var mediaSession: MediaSession? = null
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
                onStateListener?.invoke(latestStateJson)
            },
            onTrackChanged = { track ->
                if (track != null && !playing) {
                    playing = engine.activePlayer.isPlaying
                }
            },
            onActivePlayerChanged = { active ->
                mediaSession?.setPlayer(active)
            },
        )
        val openApp = PendingIntent.getActivity(
            this,
            0,
            Intent(this, WebActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP or Intent.FLAG_ACTIVITY_CLEAR_TOP),
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
        )
        mediaSession = MediaSession.Builder(this, engine.sessionPlayer())
            .setSessionActivity(openApp)
            .build()
        drainPending()
    }

    override fun onGetSession(controllerInfo: MediaSession.ControllerInfo): MediaSession? = mediaSession

    override fun onTaskRemoved(rootIntent: Intent?) {
        val player = mediaSession?.player
        if (player == null || !player.playWhenReady || player.mediaItemCount == 0 || player.playbackState == Player.STATE_ENDED) {
            stopSelf()
        }
    }

    override fun onDestroy() {
        mediaSession?.run {
            release()
            mediaSession = null
        }
        if (::engine.isInitialized) engine.release()
        if (instance === this) instance = null
        playing = false
        super.onDestroy()
    }

    companion object {
        @Volatile private var instance: PlaybackService? = null
        @Volatile var playing: Boolean = false
            private set
        @Volatile var latestStateJson: String = "{\"has\":false}"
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
            runCatching { context.startForegroundService(intent) }
                .onFailure { runCatching { context.startService(intent) } }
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
