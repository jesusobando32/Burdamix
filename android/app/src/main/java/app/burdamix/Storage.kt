package app.burdamix

import android.Manifest
import android.app.Activity
import android.content.ContentValues
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.net.Uri
import android.os.Build
import android.os.Environment
import android.provider.MediaStore
import android.provider.Settings
import java.io.File
import java.security.MessageDigest

/**
 * Persistent music storage on Android.
 *
 * Keeps new downloads in public `Music/Burdamix` (either directly with All Files Access or via MediaStore export
 * so files survive app uninstall) while preserving full read access and automatic/manual migration from any
 * legacy songs stored in `getExternalFilesDir(MUSIC)/Burdamix`.
 */
object Storage {
    private val AUDIO_EXTS = setOf("mp3", "flac", "m4a", "ogg", "oga", "opus")

    @JvmStatic
    fun sharedMusic(): File = publicMusicDir()

    @JvmStatic
    fun privateMusic(context: Context): File = legacyMusicDir(context)

    @JvmStatic
    fun canWrite(dir: File): Boolean = canWriteDirectly(dir)

    /** Opens the system screen where the user grants storage access when direct public writes are desired. */
    @JvmStatic
    fun requestAccess(activity: Activity, requestCode: Int) {
        if (Build.VERSION.SDK_INT >= 30) {
            val intent = Intent(Settings.ACTION_MANAGE_APP_ALL_FILES_ACCESS_PERMISSION, Uri.parse("package:${activity.packageName}"))
            try {
                activity.startActivity(intent)
            } catch (_: Exception) {
                activity.startActivity(Intent(Settings.ACTION_MANAGE_ALL_FILES_ACCESS_PERMISSION))
            }
        } else {
            activity.requestPermissions(arrayOf(Manifest.permission.WRITE_EXTERNAL_STORAGE), requestCode)
        }
    }

    @JvmStatic
    fun publicMusicDir(): File =
        File(Environment.getExternalStoragePublicDirectory(Environment.DIRECTORY_MUSIC), "Burdamix")

    @JvmStatic
    fun legacyMusicDir(context: Context): File =
        (context.getExternalFilesDir(Environment.DIRECTORY_MUSIC) ?: context.filesDir).resolve("Burdamix")

    @JvmStatic
    fun hasAllFilesAccess(): Boolean = Build.VERSION.SDK_INT >= 30 && Environment.isExternalStorageManager()

    @JvmStatic
    fun hasReadAudioPermission(context: Context): Boolean {
        return if (Build.VERSION.SDK_INT >= 33) {
            context.checkSelfPermission(Manifest.permission.READ_MEDIA_AUDIO) == PackageManager.PERMISSION_GRANTED
        } else {
            context.checkSelfPermission(Manifest.permission.READ_EXTERNAL_STORAGE) == PackageManager.PERMISSION_GRANTED
        }
    }

    @JvmStatic
    fun canWriteDirectly(dir: File): Boolean = try {
        if (!dir.exists()) dir.mkdirs()
        if (!dir.isDirectory) false
        else {
            val probe = File(dir, ".burdamix_probe_${System.nanoTime()}")
            probe.writeText("ok")
            val ok = probe.exists()
            probe.delete()
            ok
        }
    } catch (_: Throwable) {
        false
    }

    /** Primary downloads root: public Music/Burdamix when writable, else legacy app-specific Music/Burdamix (with MediaStore export). */
    @JvmStatic
    fun primaryMusicDir(context: Context): File {
        val pub = publicMusicDir()
        if (canWriteDirectly(pub)) return pub
        return legacyMusicDir(context).apply { mkdirs() }
    }

    /** Extra music roots scanned in addition to primaryMusicDir so updates never hide existing user songs. */
    @JvmStatic
    fun extraMusicDirs(context: Context, primary: File): List<File> {
        val candidates = listOf(publicMusicDir(), legacyMusicDir(context))
        return candidates.filter { it.absolutePath != primary.absolutePath }
    }

    /** Publish an audio file into public `Music/Burdamix/<relativeSubdir>` via MediaStore on Android 10+ so it survives uninstall. */
    @JvmStatic
    fun exportToPublicMusic(context: Context, sourcePath: String, relativeSubdir: String): String? {
        val src = File(sourcePath)
        if (!src.isFile) return null
        val pub = publicMusicDir()
        if (src.absolutePath.startsWith(pub.absolutePath + File.separator)) return src.absolutePath

        if (Build.VERSION.SDK_INT < 29) {
            if (!canWriteDirectly(pub)) return null
            val destDir = if (relativeSubdir.isNotBlank()) File(pub, relativeSubdir) else pub
            destDir.mkdirs()
            val dest = File(destDir, src.name)
            return try {
                src.copyTo(dest, overwrite = true)
                if (sha256(src) == sha256(dest)) dest.absolutePath else null
            } catch (_: Throwable) {
                null
            }
        }

        val cleanSub = relativeSubdir.trim('/').replace('\\', '/')
        val relPath = if (cleanSub.isNotEmpty()) "${Environment.DIRECTORY_MUSIC}/Burdamix/$cleanSub" else "${Environment.DIRECTORY_MUSIC}/Burdamix"
        val mime = when (src.extension.lowercase()) {
            "mp3" -> "audio/mpeg"
            "flac" -> "audio/flac"
            "m4a" -> "audio/mp4"
            "ogg", "oga", "opus" -> "audio/ogg"
            else -> "audio/mpeg"
        }
        val values = ContentValues().apply {
            put(MediaStore.Audio.Media.DISPLAY_NAME, src.name)
            put(MediaStore.Audio.Media.MIME_TYPE, mime)
            put(MediaStore.Audio.Media.RELATIVE_PATH, relPath)
            put(MediaStore.Audio.Media.IS_MUSIC, 1)
            put(MediaStore.Audio.Media.IS_PENDING, 1)
        }
        val resolver = context.contentResolver
        val uri = resolver.insert(MediaStore.Audio.Media.EXTERNAL_CONTENT_URI, values) ?: return null
        return try {
            resolver.openOutputStream(uri)?.use { out ->
                src.inputStream().use { input -> input.copyTo(out) }
            } ?: return null
            val done = ContentValues().apply { put(MediaStore.Audio.Media.IS_PENDING, 0) }
            resolver.update(uri, done, null, null)
            File(pub, if (cleanSub.isNotEmpty()) "$cleanSub/${src.name}" else src.name).absolutePath
        } catch (_: Throwable) {
            runCatching { resolver.delete(uri, null, null) }
            null
        }
    }

    /** Count audio files currently stored in the legacy private folder (outside public Music/Burdamix). */
    @JvmStatic
    fun countLegacyAudio(context: Context): Int {
        val legacy = legacyMusicDir(context)
        if (!legacy.isDirectory) return 0
        return legacy.walkTopDown().count { it.isFile && it.extension.lowercase() in AUDIO_EXTS }
    }

    /**
     * Safely copy legacy private audio files to public `Music/Burdamix`, verifying SHA-256 before removing the legacy copy.
     * Resumable and idempotent.
     */
    @JvmStatic
    fun migrateLegacyToPublic(context: Context): Map<String, Int> {
        val legacy = legacyMusicDir(context)
        var migrated = 0
        var skipped = 0
        var failed = 0
        if (!legacy.isDirectory) return mapOf("migrated" to 0, "skipped" to 0, "failed" to 0)
        val pub = publicMusicDir()
        val files = legacy.walkTopDown().filter { it.isFile && it.extension.lowercase() in AUDIO_EXTS }.toList()
        for (src in files) {
            val rel = src.relativeTo(legacy).parentFile?.path?.replace(File.separatorChar, '/') ?: ""
            val targetCandidate = File(pub, if (rel.isNotEmpty()) "$rel/${src.name}" else src.name)
            if (targetCandidate.isFile && targetCandidate.length() == src.length()) {
                skipped++
                continue
            }
            val exported = exportToPublicMusic(context, src.absolutePath, rel)
            if (exported != null) {
                val dest = File(exported)
                if (dest.isFile && dest.length() == src.length() && sha256(src) == sha256(dest)) {
                    runCatching { src.delete() }
                    migrated++
                } else if (!dest.exists()) {
                    migrated++
                } else {
                    failed++
                }
            } else {
                failed++
            }
        }
        return mapOf("migrated" to migrated, "skipped" to skipped, "failed" to failed)
    }

    private fun sha256(file: File): String {
        val digest = MessageDigest.getInstance("SHA-256")
        val buf = ByteArray(16 * 1024)
        file.inputStream().use { input ->
            while (true) {
                val n = input.read(buf)
                if (n <= 0) break
                digest.update(buf, 0, n)
            }
        }
        return digest.digest().joinToString("") { "%02x".format(it) }
    }
}
