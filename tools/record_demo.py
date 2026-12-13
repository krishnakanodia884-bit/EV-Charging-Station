"""Cross-platform Playwright demo walkthrough, 12+ verification screenshots, and WebM video recorder (T8)."""

from __future__ import annotations

import argparse
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from urllib.request import urlopen

ROOT_DIR = Path(__file__).resolve().parent.parent
SCREENS_DIR = ROOT_DIR / "docs" / "screens"
DEFAULT_VIDEO_OUT = ROOT_DIR / "outputs" / "demo_run.webm"


def find_system_browser() -> Path | None:
    """Locate Chrome or Edge on Linux, macOS, or Windows without hardcoded paths."""
    for name in ("google-chrome", "chromium", "chromium-browser", "chrome", "msedge", "microsoft-edge"):
        found = shutil.which(name)
        if found:
            return Path(found)

    candidates: list[Path] = []
    if sys.platform.startswith("win"):
        roots = [
            Path(os.environ[k])
            for k in ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA")
            if os.environ.get(k)
        ]
        for base in roots:
            candidates.extend([
                base / "Google" / "Chrome" / "Application" / "chrome.exe",
                base / "Microsoft" / "Edge" / "Application" / "msedge.exe",
            ])
    elif sys.platform == "darwin":
        candidates.extend([
            Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"),
            Path("/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge"),
        ])
    else:
        candidates.extend([
            Path("/usr/bin/google-chrome"),
            Path("/usr/bin/chromium"),
            Path("/usr/bin/chromium-browser"),
            Path("/usr/bin/microsoft-edge"),
        ])
    return next((c for c in candidates if c.exists()), None)


def _pick_free_port(preferred: int = 8022) -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        try:
            s.bind(("127.0.0.1", preferred))
            return preferred
        except OSError:
            s.bind(("127.0.0.1", 0))
            return int(s.getsockname()[1])


def _wait_for_server(url: str, timeout_s: float = 20.0) -> bool:
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        try:
            with urlopen(f"{url.rstrip('/')}/api/health", timeout=2) as r:
                if r.status == 200:
                    return True
        except Exception:
            time.sleep(0.35)
    return False


def _launch_playwright_browser(p: object) -> object:
    try:
        return p.chromium.launch(headless=True)  # type: ignore[attr-defined]
    except Exception:
        exe = find_system_browser()
        if exe is None:
            raise
        return p.chromium.launch(headless=True, executable_path=str(exe))  # type: ignore[attr-defined]


def capture_with_playwright(base_url: str, out_dir: Path, video_out: Path | None = DEFAULT_VIDEO_OUT) -> list[str]:
    from playwright.sync_api import sync_playwright  # type: ignore

    out_dir.mkdir(parents=True, exist_ok=True)
    errors: list[str] = []
    with sync_playwright() as p:
        browser = _launch_playwright_browser(p)
        tmp_vid_dir = Path(tempfile.mkdtemp(prefix="ev_demo_vid_"))
        try:
            ctx = browser.new_context(
                viewport={"width": 1280, "height": 800},
                accept_downloads=True,
                record_video_dir=str(tmp_vid_dir) if video_out is not None else None,
                record_video_size={"width": 1280, "height": 800} if video_out is not None else None,
            )
            page = ctx.new_page()
            page.on("pageerror", lambda err: errors.append(f"pageerror: {err}"))
            page.on("console", lambda msg: errors.append(f"console.{msg.type}: {msg.text}") if msg.type == "error" else None)

            # 1. State view (Maharashtra)
            page.goto(base_url, wait_until="domcontentloaded")
            page.wait_for_selector("#analytics_rank_tbody", state="attached")
            page.wait_for_timeout(1400)
            page.screenshot(path=str(out_dir / "01_desktop_mh_state.png"))

            # 2. Live AHP slider update
            page.locator("#w_a").fill("0.56")
            page.locator("#w_a").dispatch_event("input")
            page.wait_for_timeout(600)
            page.screenshot(path=str(out_dir / "02_desktop_ahp_slider.png"))
            page.click("#reset_ahp_btn")
            page.wait_for_timeout(400)

            # 3. 2022 vs 2024 MoP norm toggle
            page.select_option("#norm", "2022")
            page.wait_for_timeout(700)
            page.screenshot(path=str(out_dir / "03_desktop_norm_2022.png"))
            page.select_option("#norm", "2024")
            page.wait_for_timeout(500)

            # 4-6. City fly-to + district detail panel (Mumbai, Pune, Nagpur)
            for idx, city in enumerate(("Mumbai", "Pune", "Nagpur"), start=4):
                page.fill("#district_search", city)
                page.dispatch_event("#district_search", "change")
                page.wait_for_timeout(900)
                page.screenshot(path=str(out_dir / f"0{idx}_desktop_fly_{city.lower()}.png"))

            # 7. Master Chargers & Tata validation overlay
            page.check("#chg_toggle")
            page.check("#tata_toggle")
            page.wait_for_timeout(900)
            page.screenshot(path=str(out_dir / "07_desktop_chargers_tata.png"))
            page.uncheck("#chg_toggle")
            page.uncheck("#tata_toggle")

            # 8. Light mode toggle & restore Dark
            page.click("#theme_toggle")
            page.wait_for_timeout(700)
            page.screenshot(path=str(out_dir / "08_desktop_light_mode.png"))
            page.click("#theme_toggle")
            page.wait_for_timeout(500)

            # 9. Analytics view (district table + NH corridor source table)
            page.click("#nav_analytics")
            page.wait_for_timeout(800)
            page.screenshot(path=str(out_dir / "09_desktop_analytics.png"))

            # 10. Site Optimiser run (Pune, Top 10)
            page.select_option("#opt_area", "city|Pune")
            page.click('#opt_limit_pills button[data-budget="10"]')
            page.click("#run_opt_btn")
            page.wait_for_timeout(1200)
            page.screenshot(path=str(out_dir / "10_desktop_optimiser_pune.png"))

            # 11. Export click (CSV download verification)
            with page.expect_download(timeout=10000) as dl_info:
                page.click("#export_csv_btn")
            dl = dl_info.value
            _ = dl.suggested_filename
            page.wait_for_timeout(500)
            page.screenshot(path=str(out_dir / "11_desktop_export_click.png"))

            # 12. Karnataka state switch
            page.click("#nav_explore")
            page.click('#state_pills button[data-state="karnataka"]')
            page.wait_for_timeout(1500)
            page.screenshot(path=str(out_dir / "12_desktop_karnataka.png"))

            raw_video = page.video
            ctx.close()
            if video_out is not None and raw_video is not None:
                video_out.parent.mkdir(parents=True, exist_ok=True)
                raw_video.save_as(str(video_out))

            # 13. Offline snapshot mode (?demo=offline) in fresh context
            off_ctx = browser.new_context(viewport={"width": 1280, "height": 800})
            off_page = off_ctx.new_page()
            off_page.on("pageerror", lambda err: errors.append(f"offline pageerror: {err}"))
            off_page.on("console", lambda msg: errors.append(f"offline console.{msg.type}: {msg.text}") if msg.type == "error" else None)
            off_page.goto(f"{base_url.rstrip('/')}/?demo=offline", wait_until="domcontentloaded", timeout=60000)
            off_page.wait_for_selector("#analytics_rank_tbody tr", state="attached", timeout=30000)
            off_page.wait_for_timeout(1500)
            off_page.screenshot(path=str(out_dir / "13_desktop_offline.png"))
            off_ctx.close()

            # 14. Mobile 390x844 dark responsive check
            m_ctx = browser.new_context(viewport={"width": 390, "height": 844})
            m_page = m_ctx.new_page()
            m_page.on("pageerror", lambda err: errors.append(f"mobile pageerror: {err}"))
            m_page.on("console", lambda msg: errors.append(f"mobile console.{msg.type}: {msg.text}") if msg.type == "error" else None)
            m_page.goto(base_url, wait_until="domcontentloaded", timeout=60000)
            m_page.wait_for_selector("#analytics_rank_tbody tr", state="attached", timeout=30000)
            m_page.wait_for_timeout(1300)
            m_page.screenshot(path=str(out_dir / "14_mobile_390_dark.png"))
            m_ctx.close()
        finally:
            browser.close()
            shutil.rmtree(tmp_vid_dir, ignore_errors=True)
    return errors


def main() -> None:
    parser = argparse.ArgumentParser(description="Capture 12+ desktop/mobile verification screenshots and WebM demo video.")
    parser.add_argument("--url", default=None, help="Existing server URL (default: auto-start local uvicorn)")
    parser.add_argument("--out-dir", type=Path, default=SCREENS_DIR)
    parser.add_argument("--video-out", type=Path, default=DEFAULT_VIDEO_OUT)
    parser.add_argument("--no-video", action="store_true")
    args = parser.parse_args()

    proc: subprocess.Popen[str] | None = None
    log_path = Path(tempfile.gettempdir()) / "ev_demo_uvicorn.log"
    log_f = None
    port = _pick_free_port(8022)
    base_url = args.url or f"http://127.0.0.1:{port}"
    try:
        if not args.url:
            log_f = open(log_path, "w", encoding="utf-8")
            proc = subprocess.Popen(
                [sys.executable, "-m", "uvicorn", "backend.main:app", "--host", "127.0.0.1", "--port", str(port)],
                cwd=str(ROOT_DIR),
                stdout=log_f,
                stderr=subprocess.STDOUT,
                text=True,
            )
            if not _wait_for_server(base_url, timeout_s=30.0):
                log_f.flush()
                out_log = log_path.read_text(encoding="utf-8", errors="replace")
                raise RuntimeError(f"Timed out starting local uvicorn server on {base_url}. Log:\n{out_log}")

        video_target = None if args.no_video else args.video_out
        errors = capture_with_playwright(base_url, args.out_dir, video_out=video_target)
        pngs = sorted(args.out_dir.glob("*.png"))
        print(f"Captured {len(pngs)} screenshots -> {args.out_dir}")
        if video_target and video_target.exists():
            print(f"Saved demo video -> {video_target} ({video_target.stat().st_size / 1024:.1f} KB)")
        if errors:
            for e in errors:
                print(f"BROWSER ERROR: {e}", file=sys.stderr)
            sys.exit(2)
        if len(pngs) < 12:
            print(f"Expected >= 12 screenshots, found {len(pngs)}", file=sys.stderr)
            sys.exit(3)
    finally:
        if proc is not None:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
        if log_f is not None:
            log_f.close()


if __name__ == "__main__":
    main()
