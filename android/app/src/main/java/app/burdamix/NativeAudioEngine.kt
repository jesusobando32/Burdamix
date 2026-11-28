package app.burdamix

import android.content.Context
import android.media.audiofx.Equalizer
import android.media.audiofx.LoudnessEnhancer
import android.net.Uri
import android.os.Handler
import android.os.Looper
import android.util.Log
import androidx.media3.common.AudioAttributes
import androidx.media3.common.C
import androidx.media3.common.ForwardingPlayer
import androidx.media3.common.MediaItem
import androidx.media3.common.MediaMetadata
import androidx.media3.common.PlaybackException
import androidx.media3.common.Player
import androidx.media3.exoplayer.ExoPlayer
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import kotlin.math.abs
import kotlin.math.cos
import kotlin.math.ln
import kotlin.math.pow
import kotlin.math.roundToInt
import kotlin.math.sin

/**
 * Single source of truth for Android audio playback built on Media3 ExoPlayer.
 * Supports persistent MediaLibraryService playback, gapless next-item pre-queueing
 * (when crossfade == 0), 10-band Equalizer, and optional EBU R128 loudness normalization.
 */
class NativeAudioEngine(
    private val context: Context,
    private val onStateChanged: (JSONObject) -> Unit,
    private val onTrackChanged: (NativeTrack?) -> Unit,
    private val onActivePlayerChanged: ((Player) -> Unit)? = null,
    private val onTrackMetadataUpdated: (() -> Unit)? = null,
) {
    data class NativeTrack(
        val id: String,
        val path: String,
        val title: String,
        val artist: String,
        val album: String,
        val durationSec: Int,
        val coverUrl: String,
    )

    private val main = Handler(Looper.getMainLooper())
    private val eqFreqsHz = floatArrayOf(31f, 62f, 125f, 250f, 500f, 1000f, 2000f, 4000f, 8000f, 16000f)

    private var primary: ExoPlayer = createPlayer()
    private var secondary: ExoPlayer? = null
    private var equalizer: Equalizer? = null
    private var loudnessEnhancer: LoudnessEnhancer? = null
    private var eqSessionId = C.AUDIO_SESSION_ID_UNSET

    private val queue = mutableListOf<NativeTrack>()
    private var pos = -1
    private var repeatMode = "off" // off | all | one
    private var shuffleEnabled = false
    private var volume = 0.8f
    private var fadeScalar = 1.0f
    private var muted = false
    private var crossfadeSec = 0
    private var eqOn = true
    private var eqBands = FloatArray(10) { 0f }

    private var normalizeOn = false
    private var normalizeGainDb = 0f
    private var likedCurrent = false
    private var gaplessNextPos: Int? = null

    private var userPauseRequested = false
    private var crossfading = false
    private var crossfadeStartMs = 0L
    @Volatile private var uiVisible = true
    private var lastEmittedPlaying: Boolean? = null
    private var lastEmittedId: String = ""
    private var consecutiveErrors = 0
    private var unexpectedStops = 0
    private var trackTransitionInFlight = false
    private val recentEvents = ArrayDeque<JSONObject>(50)

    fun setUiVisible(visible: Boolean) {
        uiVisible = visible
        main.post {
            if (visible) {
                emitState()
                if (primary.isPlaying) {
                    main.removeCallbacks(progressTick)
                    main.post(progressTick)
                }
            }
        }
    }

    private val crossfadeTick = object : Runnable {
        override fun run() {
            if (!crossfading) return
            val sec = secondary ?: return
            val durationMs = (crossfadeSec * 1000L).coerceAtLeast(350L)
            val elapsed = (System.currentTimeMillis() - crossfadeStartMs).coerceAtLeast(0L)
            val t = (elapsed.toDouble() / durationMs.toDouble()).coerceIn(0.0, 1.0)
            val gainOut = cos(t * Math.PI / 2.0).toFloat()
            val gainIn = sin(t * Math.PI / 2.0).toFloat()
            val base = effectiveVolume()
            primary.volume = base * gainOut
            sec.volume = base * gainIn
            if (t >= 1.0) {
                finishCrossfade()
            } else {
                main.postDelayed(this, 45L)
            }
        }
    }

    private val progressTick = object : Runnable {
        override fun run() {
            val dur = primary.duration
            val cur = primary.currentPosition
            val xfWindowArmed = primary.isPlaying && crossfadeSec > 0 && repeatMode != "one" && !crossfading && hasNext() && dur > crossfadeSec * 2000L
            val left = if (xfWindowArmed) (dur - cur) else Long.MAX_VALUE
            if (xfWindowArmed && left in 100L..(crossfadeSec * 1000L)) {
                logEvent("crossfade_auto", currentTrack()?.id ?: "")
                advance(auto = true)
            }
            if (uiVisible) {
                emitState()
            }
            if (primary.isPlaying) {
                val delayMs = when {
                    uiVisible -> 250L
                    xfWindowArmed && left <= (crossfadeSec + 3) * 1000L -> 250L
                    xfWindowArmed -> 1000L
                    else -> 2000L
                }
                main.postDelayed(this, delayMs)
            }
        }
    }

    val activePlayer: ExoPlayer
        get() = primary

    fun sessionPlayer(): Player = SessionPlayer(primary)

    private inner class SessionPlayer(player: ExoPlayer) : ForwardingPlayer(player) {
        override fun getAvailableCommands(): Player.Commands {
            val base = super.getAvailableCommands().buildUpon()
                .add(Player.COMMAND_PLAY_PAUSE)
                .add(Player.COMMAND_STOP)
                .add(Player.COMMAND_SEEK_IN_CURRENT_MEDIA_ITEM)
            if (this@NativeAudioEngine.hasNext()) {
                base.add(Player.COMMAND_SEEK_TO_NEXT)
                base.add(Player.COMMAND_SEEK_TO_NEXT_MEDIA_ITEM)
            }
            if (this@NativeAudioEngine.queue.isNotEmpty()) {
                base.add(Player.COMMAND_SEEK_TO_PREVIOUS)
                base.add(Player.COMMAND_SEEK_TO_PREVIOUS_MEDIA_ITEM)
            }
            return base.build()
        }

        override fun isCommandAvailable(command: Int): Boolean = when (command) {
            Player.COMMAND_SEEK_TO_NEXT, Player.COMMAND_SEEK_TO_NEXT_MEDIA_ITEM -> this@NativeAudioEngine.hasNext()
            Player.COMMAND_SEEK_TO_PREVIOUS, Player.COMMAND_SEEK_TO_PREVIOUS_MEDIA_ITEM -> this@NativeAudioEngine.queue.isNotEmpty()
            else -> super.isCommandAvailable(command)
        }

        override fun hasNextMediaItem(): Boolean = this@NativeAudioEngine.hasNext()

        override fun hasPreviousMediaItem(): Boolean = this@NativeAudioEngine.queue.isNotEmpty()

        override fun seekToNext() = this@NativeAudioEngine.next(fromUser = true)

        override fun seekToNextMediaItem() = this@NativeAudioEngine.next(fromUser = true)

        override fun seekToPrevious() = this@NativeAudioEngine.previous()

        override fun seekToPreviousMediaItem() = this@NativeAudioEngine.previous()

        override fun play() = this@NativeAudioEngine.play()

        override fun pause() = this@NativeAudioEngine.pause(fromUser = true)
    }

    init {
        attachListener(primary)
        applyVolume()
    }

    private fun createPlayer(): ExoPlayer {
        val attrs = AudioAttributes.Builder()
            .setUsage(C.USAGE_MEDIA)
            .setContentType(C.AUDIO_CONTENT_TYPE_MUSIC)
            .build()
        return ExoPlayer.Builder(context)
            .setAudioAttributes(attrs, true)
            .setHandleAudioBecomingNoisy(true)
            .setWakeMode(C.WAKE_MODE_LOCAL)
            .build().apply {
                repeatMode = Player.REPEAT_MODE_OFF
            }
    }

    private fun attachListener(player: ExoPlayer) {
        player.addListener(object : Player.Listener {
            override fun onMediaItemTransition(mediaItem: MediaItem?, reason: Int) {
                if (player !== primary) return
                if (reason == Player.MEDIA_ITEM_TRANSITION_REASON_AUTO) {
                    val targetPos = gaplessNextPos
                    if (targetPos != null && targetPos in queue.indices && queue[targetPos].id == mediaItem?.mediaId) {
                        pos = targetPos
                        gaplessNextPos = null
                        normalizeGainDb = 0f
                        applyVolume()
                        applyNormalizationGain()
                        logEvent("gapless_auto", queue[pos].id)
                        syncGaplessNext()
                        onTrackChanged(currentTrack())
                        onTrackMetadataUpdated?.invoke()
                        emitState()
                    }
                }
            }

            override fun onPlaybackStateChanged(playbackState: Int) {
                if (player !== primary) return
                when (playbackState) {
                    Player.STATE_READY -> {
                        ensureAudioEffects(player.audioSessionId)
                        emitState()
                    }
                    Player.STATE_ENDED -> {
                        logEvent("track_ended", currentTrack()?.id ?: "")
                        onTrackEnded()
                    }
                    else -> emitState()
                }
            }

            override fun onIsPlayingChanged(isPlaying: Boolean) {
                if (player !== primary) return
                if (isPlaying) {
                    userPauseRequested = false
                    consecutiveErrors = 0
                    main.removeCallbacks(progressTick)
                    main.post(progressTick)
                    logEvent("playing", currentTrack()?.id ?: "")
                } else {
                    main.removeCallbacks(progressTick)
                    if (!userPauseRequested && !trackTransitionInFlight && player.playbackState == Player.STATE_READY && !player.playWhenReady) {
                        logEvent("paused_external", "reason=${player.playbackSuppressionReason}")
                    }
                }
                emitState()
            }

            override fun onAudioSessionIdChanged(audioSessionId: Int) {
                if (player === primary) ensureAudioEffects(audioSessionId)
            }

            override fun onPlayerError(error: PlaybackException) {
                if (player !== primary) return
                unexpectedStops++
                consecutiveErrors++
                logEvent("player_error", "${error.errorCodeName}: ${error.message ?: ""}")
                Log.e("BurdamixPlayer", "ExoPlayer error on track ${currentTrack()?.id}", error)
                if (consecutiveErrors <= minOf(queue.size.coerceAtLeast(1), 5) && hasNext()) {
                    advance(auto = true, skipBroken = true)
                } else {
                    emitState()
                }
            }
        })
    }

    fun currentTrack(): NativeTrack? = queue.getOrNull(pos)

    fun isLiked(): Boolean = likedCurrent

    fun setLiked(liked: Boolean) {
        main.post {
            likedCurrent = liked
            onTrackMetadataUpdated?.invoke()
            emitState()
        }
    }

    fun isShuffleEnabled(): Boolean = shuffleEnabled

    fun toggleShuffle(): Boolean {
        shuffleEnabled = !shuffleEnabled
        syncGaplessNext()
        onTrackMetadataUpdated?.invoke()
        emitState()
        return shuffleEnabled
    }

    fun setNormalization(enabled: Boolean, gainDb: Float) {
        main.post {
            normalizeOn = enabled
            normalizeGainDb = gainDb.coerceIn(-12f, 6f)
            applyVolume()
            applyNormalizationGain()
            emitState()
        }
    }

    fun loadQueue(tracks: List<NativeTrack>, startIndex: Int, autoPlay: Boolean, startPositionMs: Long = 0L, shuffle: Boolean = false, repeat: String = "off") {
        main.post {
            cancelCrossfade()
            queue.clear()
            queue.addAll(tracks)
            shuffleEnabled = shuffle
            repeatMode = if (repeat in listOf("off", "all", "one")) repeat else "off"
            pos = if (queue.isEmpty()) -1 else startIndex.coerceIn(0, queue.lastIndex)
            normalizeGainDb = 0f
            val track = currentTrack()
            if (track == null) {
                gaplessNextPos = null
                primary.stop()
                primary.clearMediaItems()
                onTrackChanged(null)
                onTrackMetadataUpdated?.invoke()
                emitState()
                return@post
            }
            prepareAndStart(track, autoPlay, startPositionMs, fadeSeconds = 0)
        }
    }

    fun updateQueueOrder(tracks: List<NativeTrack>, newPos: Int) {
        main.post {
            queue.clear()
            queue.addAll(tracks)
            pos = if (queue.isEmpty()) -1 else newPos.coerceIn(0, queue.lastIndex)
            syncGaplessNext()
            emitState()
        }
    }

    fun jumpTo(index: Int, fadeSeconds: Int = 0) {
        main.post {
            val target = queue.getOrNull(index) ?: return@post
            pos = index
            normalizeGainDb = 0f
            prepareAndStart(target, autoPlay = true, startPositionMs = 0L, fadeSeconds = fadeSeconds)
        }
    }

    fun play() {
        main.post {
            val track = currentTrack() ?: return@post
            userPauseRequested = false
            if (primary.mediaItemCount == 0) {
                prepareAndStart(track, autoPlay = true, startPositionMs = 0L, fadeSeconds = 0)
            } else {
                if (primary.playbackState == Player.STATE_ENDED) primary.seekTo(0L)
                primary.playWhenReady = true
                primary.play()
            }
            emitState()
        }
    }

    fun pause(fromUser: Boolean = true) {
        main.post {
            cancelCrossfade()
            userPauseRequested = fromUser
            if (fromUser) logEvent("user_pause", currentTrack()?.id ?: "")
            primary.playWhenReady = false
            primary.pause()
            emitState()
        }
    }

    fun toggle() {
        main.post {
            if (primary.isPlaying) pause(fromUser = true) else play()
        }
    }

    fun seekTo(positionMs: Long) {
        main.post {
            val clamped = positionMs.coerceAtLeast(0L)
            primary.seekTo(clamped)
            emitState()
        }
    }

    fun next(fromUser: Boolean = true) {
        main.post { advance(auto = !fromUser) }
    }

    fun previous() {
        main.post {
            if (queue.isEmpty()) return@post
            if (primary.currentPosition > 3000L || (pos <= 0 && repeatMode != "all")) {
                primary.seekTo(0L)
                emitState()
                return@post
            }
            val prevPos = if (pos <= 0) queue.lastIndex else pos - 1
            pos = prevPos
            normalizeGainDb = 0f
            val track = currentTrack() ?: return@post
            prepareAndStart(track, autoPlay = true, startPositionMs = 0L, fadeSeconds = 0)
        }
    }

    fun setRepeat(mode: String) {
        main.post {
            repeatMode = if (mode in listOf("off", "all", "one")) mode else "off"
            syncGaplessNext()
            emitState()
        }
    }

    fun setShuffle(enabled: Boolean) {
        main.post {
            shuffleEnabled = enabled
            syncGaplessNext()
            onTrackMetadataUpdated?.invoke()
            emitState()
        }
    }

    fun setVolume(vol: Float, isMuted: Boolean, fade: Float = fadeScalar) {
        main.post {
            volume = vol.coerceIn(0f, 1f)
            muted = isMuted
            fadeScalar = fade.coerceIn(0f, 1f)
            applyVolume()
            emitState()
        }
    }

    fun setCrossfade(seconds: Int) {
        main.post {
            crossfadeSec = seconds.coerceIn(0, 12)
            syncGaplessNext()
            emitState()
        }
    }

    fun setEqualizer(on: Boolean, bands: FloatArray) {
        main.post {
            eqOn = on
            if (bands.size == 10) {
                eqBands = bands.copyOf()
            }
            applyEqualizer()
            emitState()
        }
    }

    /** Release active file handle if any track in [ids] is currently loaded (e.g. before tag editing or deletion). */
    fun releaseIfLoaded(ids: Set<String>) {
        main.post {
            val cur = currentTrack()
            if (cur != null && cur.id in ids) {
                cancelCrossfade()
                gaplessNextPos = null
                userPauseRequested = true
                primary.stop()
                primary.clearMediaItems()
                logEvent("released_file", cur.id)
                emitState()
            }
        }
    }

    fun snapshotJson(): JSONObject {
        val track = currentTrack()
        return JSONObject().apply {
            put("has", track != null)
            put("id", track?.id ?: "")
            put("pos", pos)
            put("queueSize", queue.size)
            put("title", track?.title ?: "")
            put("artist", track?.artist ?: "")
            put("album", track?.album ?: "")
            put("cover", track?.coverUrl ?: "")
            put("playing", primary.isPlaying)
            put("playWhenReady", primary.playWhenReady)
            put("playbackState", primary.playbackState)
            put("positionMs", primary.currentPosition.coerceAtLeast(0L))
            val dur = primary.duration
            put("durationMs", if (dur > 0L) dur else (track?.durationSec ?: 0) * 1000L)
            put("shuffle", shuffleEnabled)
            put("repeat", repeatMode)
            put("liked", likedCurrent)
            put("normalizeOn", normalizeOn)
            put("gaplessReady", gaplessNextPos != null)
            put("volume", volume.toDouble())
            put("muted", muted)
            put("crossfade", crossfadeSec)
            put("unexpectedStops", unexpectedStops)
        }
    }

    fun diagnosticsJson(): JSONObject = JSONObject().apply {
        put("engine", "media3-exoplayer")
        put("unexpectedStops", unexpectedStops)
        put("consecutiveErrors", consecutiveErrors)
        put("queueSize", queue.size)
        put("currentId", currentTrack()?.id ?: "")
        put("audioSessionId", primary.audioSessionId)
        put("equalizerActive", equalizer != null && eqOn)
        put("normalizeOn", normalizeOn)
        put("gaplessReady", gaplessNextPos != null)
        val arr = JSONArray()
        recentEvents.forEach { arr.put(it) }
        put("events", arr)
    }

    fun release() {
        main.removeCallbacks(progressTick)
        cancelCrossfade()
        runCatching { equalizer?.release() }
        runCatching { loudnessEnhancer?.release() }
        equalizer = null
        loudnessEnhancer = null
        primary.release()
        secondary?.release()
        secondary = null
    }

    // --- internal ---

    private fun buildMediaItem(track: NativeTrack): MediaItem? {
        val file = File(track.path)
        if (!file.isFile) return null
        val builder = MediaItem.Builder()
            .setMediaId(track.id)
            .setUri(Uri.fromFile(file))
        val metaBuilder = MediaMetadata.Builder()
            .setTitle(track.title)
            .setArtist(track.artist)
            .setAlbumTitle(track.album)
        if (track.coverUrl.isNotBlank()) {
            metaBuilder.setArtworkUri(Uri.parse(track.coverUrl))
        }
        return builder.setMediaMetadata(metaBuilder.build()).build()
    }

    private fun nextPosForGapless(): Int? {
        if (crossfadeSec > 0 || repeatMode == "one" || queue.isEmpty() || pos < 0) return null
        val candidate = pos + 1
        return when {
            candidate < queue.size -> candidate
            repeatMode == "all" && queue.size > 1 -> 0
            else -> null
        }
    }

    /** Pre-queue the immediate next track into ExoPlayer so crossfade=0 transitions are true gapless. */
    private fun syncGaplessNext() {
        if (crossfading || primary.mediaItemCount == 0) {
            gaplessNextPos = null
            return
        }
        val curIdx = primary.currentMediaItemIndex.coerceAtLeast(0)
        if (primary.mediaItemCount > curIdx + 1) {
            primary.removeMediaItems(curIdx + 1, primary.mediaItemCount)
        }
        val np = nextPosForGapless()
        val nextTrack = np?.let { queue.getOrNull(it) }
        val nextItem = nextTrack?.let { buildMediaItem(it) }
        if (nextItem != null) {
            primary.addMediaItem(nextItem)
            gaplessNextPos = np
        } else {
            gaplessNextPos = null
        }
    }

    private fun prepareAndStart(track: NativeTrack, autoPlay: Boolean, startPositionMs: Long, fadeSeconds: Int) {
        trackTransitionInFlight = true
        val item = buildMediaItem(track)
        if (item == null) {
            trackTransitionInFlight = false
            unexpectedStops++
            logEvent("missing_file", track.id)
            if (hasNext()) advance(auto = true, skipBroken = true)
            return
        }

        val canCrossfade = autoPlay && fadeSeconds > 0 && primary.isPlaying && startPositionMs == 0L
        if (canCrossfade) {
            gaplessNextPos = null
            val sec = secondary ?: createPlayer().also { attachListener(it); secondary = it }
            cancelCrossfade(stopSecondary = false)
            sec.setMediaItem(item)
            sec.volume = 0f
            sec.prepare()
            sec.playWhenReady = true
            sec.play()
            crossfading = true
            crossfadeStartMs = System.currentTimeMillis()
            main.post(crossfadeTick)
        } else {
            cancelCrossfade()
            primary.setMediaItem(item)
            if (startPositionMs > 0L) primary.seekTo(startPositionMs)
            primary.volume = effectiveVolume()
            primary.prepare()
            userPauseRequested = !autoPlay
            primary.playWhenReady = autoPlay
            if (autoPlay) primary.play() else primary.pause()
            syncGaplessNext()
        }

        trackTransitionInFlight = false
        onTrackChanged(track)
        onTrackMetadataUpdated?.invoke()
        emitState()
        logEvent("track_start", track.id)
    }

    private fun finishCrossfade() {
        main.removeCallbacks(crossfadeTick)
        crossfading = false
        val sec = secondary ?: return
        val old = primary
        old.playWhenReady = false
        old.pause()
        old.stop()
        old.clearMediaItems()
        primary = sec
        secondary = old
        primary.volume = effectiveVolume()
        ensureAudioEffects(primary.audioSessionId)
        syncGaplessNext()
        onActivePlayerChanged?.invoke(sessionPlayer())
        emitState()
    }

    private fun cancelCrossfade(stopSecondary: Boolean = true) {
        main.removeCallbacks(crossfadeTick)
        crossfading = false
        if (stopSecondary) {
            secondary?.let {
                it.playWhenReady = false
                it.pause()
                it.stop()
                it.clearMediaItems()
            }
        }
        primary.volume = effectiveVolume()
    }

    private fun onTrackEnded() {
        if (repeatMode == "one") {
            primary.seekTo(0L)
            primary.playWhenReady = true
            primary.play()
            return
        }
        advance(auto = true)
    }

    private fun hasNext(): Boolean =
        queue.isNotEmpty() && (pos + 1 < queue.size || repeatMode == "all")

    private fun advance(auto: Boolean, skipBroken: Boolean = false) {
        if (queue.isEmpty()) return
        if (auto && repeatMode == "one" && !skipBroken) {
            primary.seekTo(0L)
            primary.playWhenReady = true
            primary.play()
            return
        }
        var nextPos = pos + 1
        if (nextPos >= queue.size) {
            if (repeatMode != "all") {
                if (auto) {
                    userPauseRequested = true
                    primary.playWhenReady = false
                    primary.pause()
                    primary.seekTo(0L)
                    emitState()
                }
                return
            }
            nextPos = 0
        }
        pos = nextPos
        normalizeGainDb = 0f
        val nextTrack = currentTrack() ?: return
        val fade = if (auto && !skipBroken) crossfadeSec else 0
        prepareAndStart(nextTrack, autoPlay = true, startPositionMs = 0L, fadeSeconds = fade)
    }

    private fun effectiveVolume(): Float {
        if (muted) return 0f
        var base = volume * volume * fadeScalar
        if (normalizeOn && normalizeGainDb < 0f) {
            val scale = 10.0.pow(normalizeGainDb / 20.0).toFloat()
            base *= scale
        }
        return base.coerceIn(0f, 1f)
    }

    private fun applyVolume() {
        if (!crossfading) {
            primary.volume = effectiveVolume()
        }
    }

    private fun ensureAudioEffects(sessionId: Int) {
        if (sessionId == C.AUDIO_SESSION_ID_UNSET || sessionId == 0) return
        if (sessionId == eqSessionId && equalizer != null && loudnessEnhancer != null) {
            applyEqualizer()
            applyNormalizationGain()
            return
        }
        runCatching { equalizer?.release() }
        runCatching { loudnessEnhancer?.release() }
        equalizer = null
        loudnessEnhancer = null
        eqSessionId = sessionId
        runCatching {
            Equalizer(0, sessionId).also { eq ->
                equalizer = eq
                applyEqualizer()
            }
        }.onFailure { err ->
            Log.w("BurdamixPlayer", "Device Equalizer unavailable: ${err.message}")
        }
        runCatching {
            LoudnessEnhancer(sessionId).also { le ->
                loudnessEnhancer = le
                applyNormalizationGain()
            }
        }.onFailure { err ->
            Log.w("BurdamixPlayer", "LoudnessEnhancer unavailable: ${err.message}")
        }
    }

    private fun applyNormalizationGain() {
        val le = loudnessEnhancer ?: return
        runCatching {
            if (!normalizeOn || normalizeGainDb <= 0f) {
                le.setTargetGain(0)
                le.enabled = false
            } else {
                le.setTargetGain((normalizeGainDb * 100f).roundToInt().coerceIn(0, 600))
                le.enabled = true
            }
        }
    }

    private fun applyEqualizer() {
        val eq = equalizer ?: return
        runCatching {
            eq.enabled = eqOn
            if (!eqOn) return
            val range = eq.bandLevelRange
            val minMb = range[0].toFloat()
            val maxMb = range[1].toFloat()
            val nBands = eq.numberOfBands.toInt()
            for (b in 0 until nBands) {
                val centerHz = (eq.getCenterFreq(b.toShort()) / 1000.0).coerceAtLeast(20.0)
                val logCenter = ln(centerHz)
                var bestIdx = 0
                var bestDist = Double.MAX_VALUE
                for (i in eqFreqsHz.indices) {
                    val d = abs(ln(eqFreqsHz[i].toDouble()) - logCenter)
                    if (d < bestDist) {
                        bestDist = d
                        bestIdx = i
                    }
                }
                val mb = (eqBands[bestIdx] * 100f).coerceIn(minMb, maxMb).roundToInt().toShort()
                eq.setBandLevel(b.toShort(), mb)
            }
        }
    }

    private fun logEvent(kind: String, detail: String) {
        if (recentEvents.size >= 50) recentEvents.removeFirst()
        recentEvents.addLast(
            JSONObject().apply {
                put("ts", System.currentTimeMillis())
                put("kind", kind)
                put("detail", detail.take(120))
            }
        )
    }

    private fun emitState() {
        val nowPlaying = primary.isPlaying
        val nowId = currentTrack()?.id ?: ""
        if (!uiVisible && lastEmittedPlaying == nowPlaying && lastEmittedId == nowId) {
            return
        }
        lastEmittedPlaying = nowPlaying
        lastEmittedId = nowId
        onStateChanged(snapshotJson())
    }
}
