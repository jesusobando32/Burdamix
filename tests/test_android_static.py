"""The Android app static contract tests: checks Kotlin, Manifest, resources, Python host, and JS agree on names,
permissions, security boundaries, Media3 player service, KeepAliveService, QR scanner, theme picker, and storage."""
import os
import re
import xml.etree.ElementTree as ET

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
APP = os.path.join(ROOT, "android", "app", "src", "main")
KOTLIN = os.path.join(APP, "java", "app", "burdamix")
WEB = os.path.join(ROOT, "gui", "web")
ANDROID_NS = "{http://schemas.android.com/apk/res/android}"


def read(*parts):
    with open(os.path.join(*parts), encoding="utf-8") as f:
        return f.read()


def manifest():
    return ET.parse(os.path.join(APP, "AndroidManifest.xml")).getroot()


def test_the_manifest_declares_the_player_service_as_media_playback_and_the_permissions_it_needs():
    root = manifest()
    permissions = {p.get(ANDROID_NS + "name") for p in root.findall("uses-permission")}
    assert {"android.permission.FOREGROUND_SERVICE", "android.permission.FOREGROUND_SERVICE_MEDIA_PLAYBACK",
            "android.permission.POST_NOTIFICATIONS", "android.permission.WAKE_LOCK"} <= permissions
    service = next(s for s in root.iter("service") if s.get(ANDROID_NS + "name") == ".PlaybackService")
    assert service.get(ANDROID_NS + "foregroundServiceType") == "mediaPlayback"
    actions = {a.get(ANDROID_NS + "name") for a in service.iter("action")}
    assert "androidx.media3.session.MediaSessionService" in actions
    assert os.path.isfile(os.path.join(KOTLIN, "PlaybackService.kt"))
    assert os.path.isfile(os.path.join(KOTLIN, "NativeAudioEngine.kt"))
    assert os.path.isfile(os.path.join(KOTLIN, "Storage.kt"))


def test_the_notification_brings_back_the_running_app_instead_of_starting_a_second_python():
    activity = next(a for a in manifest().iter("activity") if a.get(ANDROID_NS + "name") == ".WebActivity")
    assert activity.get(ANDROID_NS + "launchMode") == "singleTask"


def test_the_file_provider_matches_what_the_code_and_the_share_folder_expect():
    provider = next(p for p in manifest().iter("provider"))
    assert provider.get(ANDROID_NS + "authorities") == "${applicationId}.fileprovider" and provider.get(ANDROID_NS + "exported") == "false"
    assert '"${context.packageName}.fileprovider"' in read(KOTLIN, "Platform.kt")
    paths = ET.parse(os.path.join(APP, "res", "xml", "file_paths.xml")).getroot()
    cache = paths.find("cache-path")
    assert cache.get("path") == "share/"
    assert 'cacheDir.resolve("share")' in read(KOTLIN, "WebActivity.kt") and 'File(context.cacheDir, "share")' in read(KOTLIN, "Platform.kt")


def test_every_method_the_page_calls_on_the_bridge_exists_in_kotlin():
    kotlin = read(KOTLIN, "WebActivity.kt")
    exposed = set(re.findall(r"@JavascriptInterface\s+fun (\w+)", kotlin))
    used = set()
    for name in os.listdir(WEB):
        if name.endswith(".js"):
            text = read(WEB, name)
            used |= set(re.findall(r"BurdamixAndroid\.(\w+)", text)) | (set(re.findall(r"\bhost\.(\w+)\(", text)) if name in ("android.js", "androidmedia.js") else set())
    assert used and used <= exposed | {"methods", "call"}, used - exposed


def test_the_words_kotlin_sends_to_the_page_are_understood_by_the_page():
    page = read(WEB, "androidmedia.js")
    assert '"play"' in page and '"pause"' in page and '"toggle"' in page and '"next"' in page and '"previous"' in page
    assert "window.__burdamixMedia" in read(KOTLIN, "WebActivity.kt") and "window.burdamixBack" in read(KOTLIN, "WebActivity.kt")
    assert "window.burdamixBack = back" in read(WEB, "mobile.js")
    assert "window.__burdamixNativeState" in read(KOTLIN, "WebActivity.kt") and "window.__burdamixNativeState" in page


def test_the_page_sends_the_player_state_that_the_service_reads():
    sent = set(re.findall(r"\b(has|title|artist|album|cover|playing|position|duration|shuffle|userPaused):", read(WEB, "androidmedia.js")))
    assert {"has", "title", "artist", "album", "playing", "position", "duration", "shuffle"} <= sent
    assert "window.__nativeMedia" in read(WEB, "player.js")
    assert "NativePlayer" in read(WEB, "player.js") and "NativePlayer" in read(WEB, "androidmedia.js")


def test_every_drawable_and_resource_the_code_names_exists_and_is_valid_xml():
    named = set()
    for name in ("PlaybackService.kt", "KeepAliveService.kt", "WebActivity.kt", "Platform.kt"):
        named |= set(re.findall(r"R\.drawable\.(\w+)", read(KOTLIN, name)))
    assert "ic_stat_burdamix" in named
    required_drawables = {
        "ic_stat_burdamix",
        "ic_previous",
        "ic_next",
        "ic_play",
        "ic_pause",
        "ic_shuffle_on",
        "ic_shuffle_off",
        "ic_heart_on",
        "ic_heart_off",
    }
    for drawable in named | required_drawables:
        path = os.path.join(APP, "res", "drawable", drawable + ".xml")
        assert os.path.isfile(path), drawable
        assert ET.parse(path).getroot().tag == "vector"


def test_the_python_host_takes_the_share_folder_the_activity_passes():
    import ast
    tree = ast.parse(read(APP, "python", "burdamix_host.py"))
    start_fn = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "start")
    params = [a.arg for a in start_fn.args.args]
    required = len(params) - len(start_fn.args.defaults)
    call = re.search(r'callAttr\(\s*"start",\s*(.*?)\s*\)', read(KOTLIN, "WebActivity.kt"), re.S).group(1)
    arg_count = len([a for a in re.split(r",\s*(?![^(]*\))", call.replace("\n", " ")) if a.strip()])
    assert required <= arg_count <= len(params)


def test_the_back_gesture_leaves_the_music_playing_and_only_closes_the_app_when_nothing_plays():
    kotlin = read(KOTLIN, "WebActivity.kt")
    assert "moveTaskToBack(true)" in kotlin and "finish()" in kotlin and "PlaybackService.playing" in kotlin
    assert "enableOnBackInvokedCallback" in read(APP, "AndroidManifest.xml")


def test_the_service_that_keeps_downloads_alive_is_declared_and_watches_python():
    root = manifest()
    permissions = {p.get(ANDROID_NS + "name") for p in root.findall("uses-permission")}
    assert "android.permission.FOREGROUND_SERVICE_DATA_SYNC" in permissions
    service = next(s for s in root.iter("service") if s.get(ANDROID_NS + "name") == ".KeepAliveService")
    assert service.get(ANDROID_NS + "foregroundServiceType") == "dataSync" and service.get(ANDROID_NS + "exported") == "false"
    kotlin = read(KOTLIN, "KeepAliveService.kt")
    assert 'callAttr("busy")' in kotlin and "stopSelf()" in kotlin
    assert "keepAlive" in read(KOTLIN, "WebActivity.kt") and "host.keepAlive" in read(WEB, "androidmedia.js")


def test_the_page_learns_about_the_players_state_even_if_the_webview_has_no_media_session():
    """Android's WebView may not define navigator.mediaSession: the call to the notification must not sit behind that check."""
    player = read(WEB, "player.js")
    for name in ("setMediaSession", "syncMediaState"):
        body = player.split(f"function {name}(", 1)[1].split("\n}\n", 1)[0]
        guard = body.split("\n", 1)[1].split("\n", 1)[0] if name == "syncMediaState" else body
        assert "notifyNative" in guard or "notifyNative" in body.split('mediaSession" in navigator')[1].split("\n")[0], name
    assert "const notifyNative" in player


def test_the_page_warns_when_notifications_are_off_and_can_open_the_settings():
    page, kotlin = read(WEB, "androidmedia.js"), read(KOTLIN, "Platform.kt")
    assert "notificationsEnabled" in page and "openNotificationSettings" in page
    assert "areNotificationsEnabled" in kotlin and "ACTION_APP_NOTIFICATION_SETTINGS" in kotlin


def test_the_phone_has_no_needle_no_glass_blur_and_the_audio_asks_for_big_buffers():
    css, player = read(WEB, "mobile.css"), read(WEB, "player.js")
    assert re.search(r"\.android #tonearm[^{]*\{\s*display:\s*none", css)
    assert re.search(r"\.android \*[^{]*\{[^}]*backdrop-filter:\s*none\s*!important", css)
    assert 'latencyHint: "playback"' in player and "armShown()" in player
    assert "pulseMobile" in player


def test_the_native_media3_engine_owns_audio_focus_becoming_noisy_and_wakelock():
    engine = read(KOTLIN, "NativeAudioEngine.kt")
    service = read(KOTLIN, "PlaybackService.kt")
    assert "setAudioAttributes(attrs, true)" in engine
    assert "setHandleAudioBecomingNoisy(true)" in engine
    assert "WAKE_MODE_LOCAL" in engine
    assert "MediaLibraryService" in service
    assert "onDestroy" in read(KOTLIN, "WebActivity.kt")
    assert "Do NOT stop PlaybackService" in read(KOTLIN, "WebActivity.kt")


def test_the_songs_live_in_the_shared_music_folder_and_the_permission_for_it_is_declared_and_asked():
    permissions = {p.get(ANDROID_NS + "name") for p in manifest().findall("uses-permission")}
    assert "android.permission.MANAGE_EXTERNAL_STORAGE" in permissions
    storage = read(KOTLIN, "Storage.kt")
    assert "DIRECTORY_MUSIC" in storage and "ACTION_MANAGE_APP_ALL_FILES_ACCESS_PERMISSION" in storage
    activity = read(KOTLIN, "WebActivity.kt")
    assert "Storage.canWrite" in activity and "Storage.privateMusic" in activity
    assert "old_music_dir" in read(APP, "python", "burdamix_host.py") and "old.path" in activity


def test_the_settings_button_that_opens_the_folder_reaches_the_file_manager_through_the_platform():
    assert "fun openFolder" in read(KOTLIN, "Platform.kt") and "Platform.openFolder" in read(APP, "python", "burdamix_host.py")
    assert "#set-folder-open" not in re.search(r"\.android #set-folder[^{]*\{", read(WEB, "mobile.css")).group(0)


def test_the_import_window_can_scan_a_qr_with_the_camera_and_every_piece_of_it_is_wired():
    permissions = {p.get(ANDROID_NS + "name") for p in manifest().findall("uses-permission")}
    assert "android.permission.CAMERA" in permissions
    camera = next(f for f in manifest().findall("uses-feature") if f.get(ANDROID_NS + "name") == "android.hardware.camera")
    assert camera.get(ANDROID_NS + "required") == "false"
    activity = read(KOTLIN, "WebActivity.kt")
    assert "onPermissionRequest" in activity and "RESOURCE_VIDEO_CAPTURE" in activity and "Manifest.permission.CAMERA" in activity
    assert os.path.isfile(os.path.join(WEB, "jsqr.js")) and 'src="scan.js"' in read(WEB, "index.html")
    scan = read(WEB, "scan.js")
    assert "jsqr.js" in scan and "getUserMedia" in scan and "openQrScanner" in scan
    assert 'id="im-scan"' in read(WEB, "share.js") and "openQrScanner" in read(WEB, "share.js")


def test_the_back_gesture_closes_the_scanner_before_anything_else():
    mobile = read(WEB, "mobile.js")
    assert mobile.index("qr-scan") < mobile.index('shown("dialog")')


def test_the_messages_that_pop_up_use_the_width_of_the_phone_with_a_margin_and_never_squeeze_their_text():
    css = read(WEB, "mobile.css")
    rule = re.search(r"#toasts \{ left: (\d+)px; right: (\d+)px; transform: none;", css)
    assert rule and rule.group(1) == rule.group(2) and int(rule.group(1)) >= 12
    assert re.search(r"\.ctx \{ max-width: calc\(100vw - \d+px\); \}", css)


def test_a_playlist_code_read_by_the_camera_is_not_shown_in_the_import_window():
    share = read(WEB, "share.js")
    assert "viaScan" in share and '$("#im-drop").hidden = viaScan' in share
    assert ".sh-drop[hidden]" in read(WEB, "crate.css")


def test_the_interface_colour_can_be_chosen_from_sixteen_tones_of_the_same_soft_style():
    theme = read(WEB, "theme.js")
    hues = re.findall(r'\["([^"]+)", (\d+)\]', theme)
    assert len(hues) == 16 and len({name for name, _ in hues}) == 16 and "Lima" in dict(hues)
    assert {"Rojo", "Azul", "Morado", "Amarillo", "Verde"} <= {name for name, _ in hues}
    assert "#b5ef4a" in theme and "localStorage" in theme
    html = read(WEB, "index.html")
    assert 'id="accent-swatches"' in html
    assert html.index('src="theme.js"') < html.index('src="android.js"')
    assert "--pc: var(--accent)" in read(WEB, "player.css")


def test_the_line_that_plays_is_kept_in_the_middle_of_the_lyrics_box():
    lyrics, css = read(WEB, "lyrics.js"), read(WEB, "player.css")
    assert "clientHeight / 2" in lyrics and ".38" not in lyrics
    assert re.search(r"\.ly-body \{ position: relative;", css)


def test_webview_hardening_blocks_unsafe_schemes_and_file_access():
    activity = read(KOTLIN, "WebActivity.kt")
    assert "allowFileAccess = false" in activity
    assert "allowContentAccess = false" in activity
    assert 'scheme != "https" && scheme != "http"' in activity


def test_virtual_list_and_async_init_are_wired():
    html = read(WEB, "index.html")
    assert 'src="virtual.js"' in html
    assert "mountVirtualList" in read(WEB, "virtual.js")
    assert "mountVirtualList" in read(WEB, "player.js")
    activity = read(KOTLIN, "WebActivity.kt")
    assert "initPool.execute" in activity
    assert "CompletableFuture" in activity


def test_notification_buttons_and_android_auto_without_widget():
    root = manifest()
    service_xml = next(s for s in root.iter("service") if s.get(ANDROID_NS + "name") == ".PlaybackService")
    actions = {a.get(ANDROID_NS + "name") for a in service_xml.iter("action")}
    assert {
        "androidx.media3.session.MediaLibraryService",
        "androidx.media3.session.MediaSessionService",
        "android.media.browse.MediaBrowserService",
    } <= actions
    meta = {m.get(ANDROID_NS + "name"): m.get(ANDROID_NS + "resource") for m in root.iter("meta-data")}
    assert meta.get("com.google.android.gms.car.application") == "@xml/automotive_app_desc"
    auto_xml = ET.parse(os.path.join(APP, "res", "xml", "automotive_app_desc.xml")).getroot()
    assert any(u.get("name") == "media" for u in auto_xml.findall("uses"))

    # Explicitly confirm no home-screen AppWidgetProvider was registered
    assert not any(r.iter("action") and any(a.get(ANDROID_NS + "name") == "android.appwidget.action.APPWIDGET_UPDATE" for a in r.iter("action")) for r in root.iter("receiver"))

    service_kt = read(KOTLIN, "PlaybackService.kt")
    assert "CUSTOM_ACTION_SHUFFLE" in service_kt and "CUSTOM_ACTION_LIKE" in service_kt
    assert "MediaLibraryService()" in service_kt and "LibraryCallback" in service_kt
    host = read(APP, "python", "burdamix_host.py")
    for fn in ("auto_children", "auto_search", "is_liked", "toggle_like"):
        assert f"def {fn}(" in host


def test_gapless_loudness_haptics_battery_and_spotify_share_contracts():
    engine = read(KOTLIN, "NativeAudioEngine.kt")
    assert "LoudnessEnhancer" in engine and "fun setNormalization" in engine
    assert "onMediaItemTransition" in engine and "syncGaplessNext" in engine

    activity = read(KOTLIN, "WebActivity.kt")
    assert "__burdamixSharedText" in activity and "Intent.ACTION_SEND" in activity
    assert "HapticFeedbackConstants" in activity and "fun haptic" in activity
    assert "fun isBatteryOptimized" in activity and "fun openBatterySettings" in activity

    permissions = {p.get(ANDROID_NS + "name") for p in manifest().findall("uses-permission")}
    assert "android.permission.REQUEST_IGNORE_BATTERY_OPTIMIZATIONS" in permissions
    platform = read(KOTLIN, "Platform.kt")
    assert "isIgnoringBatteryOptimizations" in platform and "openBatterySettings" in platform

    player_js = read(WEB, "player.js")
    assert "Sonando ahora" in player_js and "A continuación" in player_js and "q-hist" in player_js


def test_performance_battery_and_ram_contracts():
    activity = read(KOTLIN, "WebActivity.kt")
    assert "override fun onTrimMemory(" in activity
    assert "web.onPause()" in activity and "web.onResume()" in activity
    assert "setUiVisible(true)" in activity and "setUiVisible(false)" in activity

    engine = read(KOTLIN, "NativeAudioEngine.kt")
    assert "fun setUiVisible(" in engine and "uiVisible" in engine

    host = read(APP, "python", "burdamix_host.py")
    assert "def trim_memory(" in host

    pcss = read(WEB, "player.css")
    assert "transform: scaleY(" in pcss and "@keyframes bars" in pcss

    fx = read(WEB, "fx.js")
    assert ".bg .glow" in fx

    player_js = read(WEB, "player.js")
    assert "syncTickTimer" in player_js and "Intl.Collator" in player_js
    lyrics_js = read(WEB, "lyrics.js")
    assert "syncLyricsTimer" in lyrics_js and "lineEls" in lyrics_js


def test_v2_features_wired_in_android_and_web():
    manifest = read(APP, "AndroidManifest.xml")
    assert "android.permission.ACCESS_NETWORK_STATE" in manifest

    platform = read(KOTLIN, "Platform.kt")
    assert "fun isOnWifi(): Boolean" in platform

    activity = read(KOTLIN, "WebActivity.kt")
    assert "fun isOnWifi(): Boolean" in activity

    host = read(APP, "python", "burdamix_host.py")
    assert "BURDAMIX_APP_VERSION" in host and "_is_on_wifi" in host

    html = read(WEB, "index.html")
    assert 'id="lib-tools-btn"' in html
    assert 'id="tools-maintenance"' in html
    assert 'id="st-wrapped-btn"' in html
    assert 'id="set-wifi-only"' in html


def test_v3_features_wired_in_android_and_web():
    manifest = read(APP, "AndroidManifest.xml")
    assert "android.permission.BLUETOOTH_CONNECT" in manifest
    assert "android.app.shortcuts" in manifest

    shortcuts = read(APP, "res", "xml", "shortcuts.xml")
    for name in ("resume", "liked_shuffle", "search", "library"):
        assert name in shortcuts
    strings = read(APP, "res", "values", "strings.xml")
    assert "sc_resume_short" in strings

    platform = read(KOTLIN, "Platform.kt")
    assert "fun currentAudioOutput(): String" in platform
    assert "fun openAudioOutputSwitcher(): Boolean" in platform

    activity = read(KOTLIN, "WebActivity.kt")
    for m in ("currentAudioOutput", "openAudioOutputSwitcher", "requestBluetoothPermission", "pickExternalFolder"):
        assert f"fun {m}(" in activity

    html = read(WEB, "index.html")
    for eid in ('id="pl-devices"', 'id="eq-auto-device"', 'id="extra-folders-card"', 'id="tags-scan-incomplete"'):
        assert eid in html


def test_startup_stays_on_inicio_and_awaits_bridge_without_flicker():
    app_js = read(WEB, "app.js")
    assert 'if (st && st.configured === false) { show("tutorial")' not in app_js
    assert "await apiReady" in app_js

    mobile_js = read(WEB, "mobile.js")
    assert "tries++" not in mobile_js
    assert 'startMode !== "loading"' in mobile_js
    assert "ms-top" in mobile_js and "consumePermissionsRefresh" in mobile_js

    player_js = read(WEB, "player.js")
    assert "libPromise" in player_js and "libRescanQueued" in player_js
    assert "consumePermissionsRefresh" in player_js
    assert "} finally {\n      P.ready = true;" in player_js or "} finally {\r\n      P.ready = true;" in player_js

    android_js = read(WEB, "android.js")
    activity_kt = read(KOTLIN, "WebActivity.kt")
    storage_kt = read(KOTLIN, "Storage.kt")
    for hook in ("initBridge", "__burdamixBridgeReady", "__burdamixBridgeError"):
        assert hook in android_js and hook in activity_kt
    assert "fun consumePermissionsRefresh(" in activity_kt
    extra_body = storage_kt.split("fun extraMusicDirs(", 1)[1].split("\n    }", 1)[0]
    assert "it.exists()" not in extra_body


def test_storage_promotion_folder_picker_and_optional_persistent_signing():
    host_py = read(APP, "python", "burdamix_host.py")
    assert "def update_music_dirs(" in host_py

    storage_kt = read(KOTLIN, "Storage.kt")
    assert "fun hasAllFilesAccess(" in storage_kt

    activity_kt = read(KOTLIN, "WebActivity.kt")
    assert "EXTRA_INITIAL_URI" in activity_kt
    assert "__burdamixFolderPickError" in activity_kt
    assert "syncMusicDirsToPython" in activity_kt

    app_js = read(WEB, "app.js")
    assert "needs_storage_permission" in app_js and "__burdamixFolderPickError" in app_js

    player_js = read(WEB, "player.js")
    assert "libFreshMs" in player_js

    gradle_kts = read(ROOT, "android", "app", "build.gradle.kts")
    android_yml = read(ROOT, ".github", "workflows", "android.yml")
    assert "BURDAMIX_KEYSTORE_PATH" in gradle_kts and "BURDAMIX_KEYSTORE_PATH" in android_yml


def test_low_end_10k_library_optimizations_contracts():
    crate_js = read(WEB, "crate.js")
    assert "groupsMemo" in crate_js and "crateState" in crate_js and "CRATE_THRESHOLD" in crate_js

    mobile_js = read(WEB, "mobile.js")
    assert "topNewestTracks" in mobile_js

    player_js = read(WEB, "player.js")
    assert "baseSortCache" in player_js and "Intl.Collator" in player_js
    for tok in ("QUEUE_PAGE", "nativeWindowSlice", "maybeReplenishNativeWindow", "sliceUpcoming", "ratio >= 0.8"):
        assert tok in player_js




