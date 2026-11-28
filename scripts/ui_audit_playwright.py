"""Auditoría automatizada de UI/UX y virtualización para Burdamix usando Playwright + Edge/Chrome."""
import argparse
import functools
import http.server
import json
import os
import socketserver
import sys
import threading
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
WEB_DIR = ROOT / "gui" / "web"


class _QuietHandler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, format, *args):
        pass


def start_server():
    handler = functools.partial(_QuietHandler, directory=str(WEB_DIR))
    httpd = socketserver.ThreadingTCPServer(("127.0.0.1", 0), handler)
    httpd.daemon_threads = True
    port = httpd.server_address[1]
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    return httpd, port


def inspect_page(page, name: str):
    return page.evaluate(
        """(viewName) => {
            const overflow = document.documentElement.scrollWidth - window.innerWidth;
            const smallTargets = [];
            const isMobile = window.innerWidth <= 760;
            if (isMobile) {
                const els = [...document.querySelectorAll('button, [role="button"], .chip-btn, input[type="checkbox"]')];
                for (const el of els) {
                    const st = getComputedStyle(el);
                    if (st.display === 'none' || st.visibility === 'hidden' || st.opacity === '0') continue;
                    const r = el.getBoundingClientRect();
                    if (r.width === 0 || r.height === 0) continue;
                    if (r.right < 0 || r.left > window.innerWidth || r.bottom < 0 || r.top > window.innerHeight) continue;
                    if (el.type === 'checkbox') continue;
                    if (r.width < 40 || r.height < 40) {
                        smallTargets.push({
                            tag: el.tagName,
                            id: el.id || '',
                            cls: el.className || '',
                            text: (el.innerText || el.getAttribute('aria-label') || '').trim().slice(0, 32),
                            w: Math.round(r.width),
                            h: Math.round(r.height),
                        });
                    }
                }
            }
            return {
                view: viewName,
                scrollWidth: document.documentElement.scrollWidth,
                innerWidth: window.innerWidth,
                overflow,
                libRows: document.querySelectorAll('#lib-list .lib-row').length,
                smallTargetsCount: smallTargets.length,
                smallTargets: smallTargets.slice(0, 15),
            };
        }""",
        name,
    )


def launch_browser(p):
    for channel in ("msedge", "chrome"):
        try:
            return p.chromium.launch(channel=channel, headless=True)
        except Exception:
            continue
    return p.chromium.launch(headless=True)


def run_audit(out_dir: Path):
    out_dir.mkdir(parents=True, exist_ok=True)
    httpd, port = start_server()
    base_url = f"http://127.0.0.1:{port}/index.html?demo"
    results = {"console_errors": [], "page_errors": [], "checks": [], "virtual_10k": {}}

    try:
        with sync_playwright() as p:
            browser = launch_browser(p)

            # --- Desktop 1366x820 ---
            ctx = browser.new_context(viewport={"width": 1366, "height": 820}, device_scale_factor=1)
            page = ctx.new_page()
            page.on("response", lambda res: results["console_errors"].append(f"HTTP {res.status}: {res.url}") if res.status >= 400 else None)
            page.on("console", lambda msg: results["console_errors"].append(msg.text) if msg.type == "error" and "status of 404" not in msg.text else None)
            page.on("pageerror", lambda err: results["page_errors"].append(str(err)))

            page.goto(base_url, wait_until="networkidle")
            page.wait_for_timeout(600)
            page.screenshot(path=str(out_dir / "desktop-home.png"))
            results["checks"].append(inspect_page(page, "desktop-home"))

            page.click('button.nav[data-view="library"]')
            page.wait_for_timeout(500)
            page.screenshot(path=str(out_dir / "desktop-library-crate.png"))
            results["checks"].append(inspect_page(page, "desktop-library-crate"))

            page.click('#lib-tabs button[data-tab="songs"]')
            page.wait_for_timeout(400)
            # Play first track to bring up the bottom player bar cleanly
            page.click('#lib-list .lib-row >> nth=0')
            page.wait_for_timeout(500)
            page.screenshot(path=str(out_dir / "desktop-library-songs.png"))
            results["checks"].append(inspect_page(page, "desktop-library-songs"))

            # Stress-test 10,000 tracks virtualization
            t0 = time.perf_counter()
            dom_before_scroll = page.evaluate("""() => {
                const tracks = [];
                for (let i = 0; i < 10000; i++) {
                    const id = 'v10k_' + i;
                    tracks.push({
                        id,
                        title: 'Canción Virtual ' + i,
                        artist: 'Artista ' + (i % 120),
                        album: 'Álbum ' + (i % 45),
                        duration: 185 + (i % 90),
                        cover: false,
                        complete: i % 2 === 0,
                        number: (i % 15) + 1,
                        disc: 1,
                        added: 1700000000 + i,
                        kind: 'track',
                        group: '',
                        url: '',
                        cover_url: '',
                        _search: ('canción virtual ' + i + ' artista ' + (i % 120) + ' álbum ' + (i % 45)).toLowerCase(),
                    });
                }
                P.tracks = tracks;
                P.byId = new Map(tracks.map(t => [t.id, t]));
                renderLibrary();
                return {
                    totalTracks: P.tracks.length,
                    domRowsTop: document.querySelectorAll('#lib-list .lib-row').length,
                };
            }""")
            render_ms = round((time.perf_counter() - t0) * 1000, 1)
            page.wait_for_timeout(200)
            dom_mid_scroll = page.evaluate("""() => {
                const sc = document.getElementById('lib-scroll');
                sc.style.scrollBehavior = 'auto';
                sc.scrollTop = 250000;
                return new Promise(resolve => {
                    requestAnimationFrame(() => requestAnimationFrame(() => {
                        const rows = [...document.querySelectorAll('#lib-list .lib-row')];
                        const scRect = sc.getBoundingClientRect();
                        const visible = rows.find(r => r.getBoundingClientRect().top >= scRect.top + 80);
                        resolve({
                            domRowsMid: rows.length,
                            firstRenderedIndex: rows[0] ? rows[0].querySelector('.lib-n')?.textContent : null,
                            visibleIndex: visible ? visible.querySelector('.lib-n')?.textContent : null,
                            scrollTop: Math.round(sc.scrollTop),
                        });
                    }));
                });
            }""")
            page.wait_for_timeout(120)
            page.screenshot(path=str(out_dir / "desktop-library-10k-virtual.png"))
            page.evaluate("() => { document.getElementById('lib-scroll').style.scrollBehavior = ''; }")
            results["virtual_10k"] = {
                "render_ms": render_ms,
                **dom_before_scroll,
                **dom_mid_scroll,
            }

            # Restore demo library before remaining captures
            page.evaluate("() => Player.open()")
            page.wait_for_timeout(400)

            page.click('#pl-eq')
            page.wait_for_timeout(300)
            page.screenshot(path=str(out_dir / "desktop-player-eq.png"))
            results["checks"].append(inspect_page(page, "desktop-player-eq"))

            page.click('#pl-queue')
            page.wait_for_timeout(300)
            page.screenshot(path=str(out_dir / "desktop-player-queue.png"))
            results["checks"].append(inspect_page(page, "desktop-player-queue"))

            page.click('button.nav[data-view="tags"]')
            page.wait_for_timeout(400)
            page.screenshot(path=str(out_dir / "desktop-tags.png"))
            results["checks"].append(inspect_page(page, "desktop-tags"))

            page.click('button.nav[data-view="stats"]')
            page.wait_for_timeout(500)
            page.screenshot(path=str(out_dir / "desktop-stats.png"))
            results["checks"].append(inspect_page(page, "desktop-stats"))

            page.click('button.nav[data-view="settings"]')
            page.wait_for_timeout(400)
            if page.locator('#tools-maintenance').count() and not page.evaluate("() => document.getElementById('tools-maintenance').open"):
                page.click('#tools-maintenance > summary')
                page.wait_for_timeout(200)
            page.click('#diag-run')
            page.wait_for_timeout(300)
            page.click('#diag-details summary')
            page.wait_for_timeout(250)
            page.evaluate("() => { const s = document.querySelector('#view-settings .scroll'); if (s) s.scrollTop = s.scrollHeight; }")
            page.wait_for_timeout(200)
            page.screenshot(path=str(out_dir / "desktop-settings-diagnostics.png"))
            results["checks"].append(inspect_page(page, "desktop-settings-diagnostics"))
            ctx.close()

            # --- Mobile 390x844 ---
            mctx = browser.new_context(viewport={"width": 390, "height": 844}, has_touch=True, is_mobile=True, device_scale_factor=2)
            mpage = mctx.new_page()
            mpage.on("console", lambda msg: results["console_errors"].append(msg.text) if msg.type == "error" else None)
            mpage.on("pageerror", lambda err: results["page_errors"].append(str(err)))

            mpage.goto(base_url, wait_until="networkidle")
            mpage.wait_for_timeout(700)
            mpage.screenshot(path=str(out_dir / "mobile-start.png"))
            results["checks"].append(inspect_page(mpage, "mobile-start"))

            mpage.click('#tabbar button[data-tab="library"]')
            mpage.wait_for_timeout(450)
            mpage.click('#lib-tabs button[data-tab="songs"]')
            mpage.wait_for_timeout(400)
            mpage.screenshot(path=str(out_dir / "mobile-library-songs.png"))
            results["checks"].append(inspect_page(mpage, "mobile-library-songs"))

            mpage.click('#lib-list .lib-row >> nth=0')
            mpage.wait_for_timeout(450)
            mpage.click('#player .pl-now')
            mpage.wait_for_timeout(550)
            mpage.screenshot(path=str(out_dir / "mobile-player-full.png"))
            results["checks"].append(inspect_page(mpage, "mobile-player-full"))

            mpage.click('#mp-close')
            mpage.wait_for_timeout(500)
            mpage.click('#tabbar button[data-tab="more"]')
            mpage.wait_for_timeout(400)
            mpage.click('#more-scroll button[data-go="settings"]')
            mpage.wait_for_timeout(450)
            if mpage.locator('#tools-maintenance').count() and not mpage.evaluate("() => document.getElementById('tools-maintenance').open"):
                mpage.click('#tools-maintenance > summary')
                mpage.wait_for_timeout(200)
            mpage.click('#diag-run')
            mpage.wait_for_timeout(300)
            mpage.click('#diag-details summary')
            mpage.wait_for_timeout(200)
            mpage.evaluate("() => { const s = document.querySelector('#view-settings .scroll'); if (s) s.scrollTop = s.scrollHeight; }")
            mpage.wait_for_timeout(200)
            mpage.screenshot(path=str(out_dir / "mobile-settings-diagnostics.png"))
            results["checks"].append(inspect_page(mpage, "mobile-settings-diagnostics"))
            mctx.close()

            # --- Narrow Mobile 360x740 ---
            nctx = browser.new_context(viewport={"width": 360, "height": 740}, has_touch=True, is_mobile=True, device_scale_factor=2)
            npage = nctx.new_page()
            npage.on("console", lambda msg: results["console_errors"].append(msg.text) if msg.type == "error" else None)
            npage.on("pageerror", lambda err: results["page_errors"].append(str(err)))
            npage.goto(base_url, wait_until="networkidle")
            npage.wait_for_timeout(600)
            npage.click('#tabbar button[data-tab="more"]')
            npage.wait_for_timeout(350)
            npage.click('#more-scroll button[data-go="settings"]')
            npage.wait_for_timeout(400)
            npage.evaluate("() => { const s = document.querySelector('#view-settings .scroll'); if (s) s.scrollTop = s.scrollHeight; }")
            npage.wait_for_timeout(200)
            npage.screenshot(path=str(out_dir / "mobile360-settings-diagnostics.png"))
            results["checks"].append(inspect_page(npage, "mobile360-settings-diagnostics"))
            nctx.close()

            browser.close()
    finally:
        httpd.shutdown()
        httpd.server_close()

    (out_dir / "report.json").write_text(json.dumps(results, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps(results, indent=2, ensure_ascii=False))
    return 0 if not results["console_errors"] and not results["page_errors"] else 1


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("out_dir")
    args = ap.parse_args()
    sys.exit(run_audit(Path(args.out_dir)))
