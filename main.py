#!/usr/bin/env python3
"""YouTube Video Downloader CLI.

A single-file Python CLI application that downloads YouTube videos as MP4
(with audio merged via FFmpeg) into a local `downloads` directory.

Dependencies are installed automatically at runtime when missing:
    - yt-dlp (Python package)
    - FFmpeg (via winget on Windows, falling back to imageio-ffmpeg)
"""

from __future__ import annotations

import argparse
import importlib
import logging
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Optional

LOGGER = logging.getLogger("youtube_downloader")

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

APP_NAME = "YouTube Video Downloader"
APP_DESCRIPTION = "Download YouTube videos as MP4 (audio included) via the command line."

DOWNLOADS_DIR_NAME = "downloads"

YTDLP_PACKAGE = "yt-dlp"
IMAGEIO_FFMPEG_PACKAGE = "imageio-ffmpeg"

YOUTUBE_URL_RE = re.compile(
    r"^(https?://)?(www\.)?(m\.)?"
    r"(youtube\.com/(watch\?v=|shorts/|embed/|v/)|youtu\.be/)"
    r"[A-Za-z0-9_-]{11}"
    r"([?&].*)?$"
)

ILLEGAL_FILENAME_CHARS = '<>:"/\\|?*'
RESERVED_WINDOWS_NAMES = {
    "CON", "PRN", "AUX", "NUL",
    "COM1", "COM2", "COM3", "COM4", "COM5", "COM6", "COM7", "COM8", "COM9",
    "LPT1", "LPT2", "LPT3", "LPT4", "LPT5", "LPT6", "LPT7", "LPT8", "LPT9",
}

# ---------------------------------------------------------------------------
# Logging
# ---------------------------------------------------------------------------


def setup_logging(verbose: bool = False) -> None:
    """Configure logging for the application."""
    level = logging.DEBUG if verbose else logging.INFO
    logging.basicConfig(
        level=level,
        format="%(asctime)s [%(levelname)s] %(message)s",
        datefmt="%H:%M:%S",
        stream=sys.stdout,
    )


# ---------------------------------------------------------------------------
# Project paths
# ---------------------------------------------------------------------------


def get_project_root() -> Path:
    """Return the directory containing this script.

    Uses the actual location of youtube_downloader.py rather than the terminal
    current working directory so downloads always land in a predictable place.
    """
    return Path(__file__).resolve().parent


def get_downloads_dir() -> Path:
    """Return the downloads directory, creating it if it does not exist."""
    downloads_dir = get_project_root() / DOWNLOADS_DIR_NAME
    downloads_dir.mkdir(parents=True, exist_ok=True)
    return downloads_dir


# ---------------------------------------------------------------------------
# Dependency management
# ---------------------------------------------------------------------------


def is_module_available(module_name: str) -> bool:
    """Return True if the given module can be imported."""
    try:
        importlib.import_module(module_name)
        return True
    except ImportError:
        return False


def run_pip_install(package: str) -> bool:
    """Install a Python package using sys.executable -m pip (no shell=True)."""
    LOGGER.info("Installing Python package: %s", package)
    try:
        result = subprocess.run(
            [sys.executable, "-m", "pip", "install", "--quiet", package],
            capture_output=True,
            text=True,
            check=False,
        )
        if result.returncode != 0:
            LOGGER.error("pip install failed for %s", package)
            LOGGER.debug("pip stderr: %s", result.stderr)
            return False
        return True
    except (OSError, subprocess.SubprocessError) as exc:
        LOGGER.error("Failed to run pip for %s: %s", package, exc)
        return False


def ensure_yt_dlp() -> bool:
    """Ensure yt-dlp is installed and importable. Returns True on success."""
    if is_module_available("yt_dlp"):
        LOGGER.info("yt-dlp already available.")
        return True
    LOGGER.info("yt-dlp not found. Installing automatically...")
    if not run_pip_install(YTDLP_PACKAGE):
        LOGGER.error("Automatic installation of yt-dlp failed.")
        return False
    if not is_module_available("yt_dlp"):
        LOGGER.error("yt-dlp installed but still not importable.")
        return False
    LOGGER.info("yt-dlp installed successfully.")
    return True


def is_ffmpeg_available() -> bool:
    """Return True if a usable ffmpeg executable can be located.

    Checks both PATH and the FFMPEG_LOCATION environment variable (set by the
    imageio-ffmpeg fallback, whose binary is not named ffmpeg.exe).
    """
    if shutil.which("ffmpeg") is not None:
        return True
    location = os.environ.get("FFMPEG_LOCATION")
    if location and Path(location).exists():
        return True
    return False


def find_ffmpeg() -> Optional[str]:
    """Return the path to a usable ffmpeg executable, or None."""
    if shutil.which("ffmpeg"):
        return shutil.which("ffmpeg")
    location = os.environ.get("FFMPEG_LOCATION")
    if location and Path(location).exists():
        return location
    return None


def find_ffprobe() -> Optional[str]:
    """Return the path to a usable ffprobe executable, or None."""
    if shutil.which("ffprobe"):
        return shutil.which("ffprobe")
    ffmpeg = find_ffmpeg()
    if ffmpeg:
        candidate = Path(ffmpeg).with_name("ffprobe.exe")
        if candidate.exists():
            return str(candidate)
        candidate = Path(ffmpeg).with_name("ffprobe")
        if candidate.exists():
            return str(candidate)
    return None


def find_js_runtime() -> Optional[str]:
    """Return the path to a JavaScript runtime (node or deno), or None.

    yt-dlp needs a JS runtime to decrypt YouTube player responses. Without one,
    downloads fail with HTTP 403 / missing-signature errors.
    """
    for name in ("node", "node.exe", "deno", "deno.exe"):
        path = shutil.which(name)
        if path:
            # Return the bare executable name so yt-dlp can resolve it via PATH.
            LOGGER.info("JavaScript runtime found: %s (%s)", name, path)
            return name
    return None


def install_js_runtime() -> bool:
    """Attempt to install node.js via winget so yt-dlp can decrypt YouTube streams."""
    if sys.platform != "win32":
        return False
    if shutil.which("winget") is None:
        return False
    if find_js_runtime():
        return True
    LOGGER.info("No JavaScript runtime found. Installing node.js via winget...")
    try:
        result = subprocess.run(
            ["winget", "install", "--id", "OpenJS.NodeJS", "-e", "--silent",
             "--accept-package-agreements", "--accept-source-agreements"],
            capture_output=True, text=True, check=False, timeout=300,
        )
        if result.returncode != 0:
            LOGGER.debug("winget node install stdout: %s", result.stdout)
            LOGGER.debug("winget node install stderr: %s", result.stderr)
            return False
    except (OSError, subprocess.SubprocessError, subprocess.TimeoutExpired) as exc:
        LOGGER.error("winget node install failed: %s", exc)
        return False
    return find_js_runtime() is not None


def ensure_js_runtime() -> bool:
    """Ensure a JS runtime is available for yt-dlp. Returns True on success."""
    if find_js_runtime():
        return True
    LOGGER.info("JavaScript runtime not found. Attempting automatic installation...")
    if install_js_runtime():
        return True
    LOGGER.warning("JavaScript runtime installation failed. Downloads may still work "
                   "for videos that do not require player decryption.")
    return False


def install_ffmpeg_via_winget() -> bool:
    """Attempt to install FFmpeg using the winget package manager (Windows).

    Returns True only if a usable ffmpeg binary is located afterwards.
    """
    if sys.platform != "win32":
        return False
    if shutil.which("winget") is None:
        LOGGER.info("winget not found on PATH.")
        return False
    LOGGER.info("Installing FFmpeg via winget...")
    try:
        result = subprocess.run(
            [
                "winget",
                "install",
                "--id",
                "Gyan.FFmpeg",
                "-e",
                "--silent",
                "--accept-package-agreements",
                "--accept-source-agreements",
            ],
            capture_output=True,
            text=True,
            check=False,
            timeout=300,
        )
        if result.returncode != 0:
            LOGGER.debug("winget install stdout: %s", result.stdout)
            LOGGER.debug("winget install stderr: %s", result.stderr)
            return False
    except (OSError, subprocess.SubprocessError, subprocess.TimeoutExpired) as exc:
        LOGGER.error("winget install failed: %s", exc)
        return False

    # winget does not always refresh PATH in the current process. Locate the
    # binary in common install locations and register it via FFMPEG_LOCATION.
    if is_ffmpeg_available():
        LOGGER.info("FFmpeg installed via winget and found on PATH.")
        return True

    local_app_data = os.environ.get("LOCALAPPDATA", "")
    search_roots = [
        Path(local_app_data) / "Microsoft" / "WinGet" / "Packages",
        Path(local_app_data) / "Programs",
        Path("C:\\Program Files"),
        Path("C:\\Program Files (x86)"),
    ]
    for root in search_roots:
        if not root.exists():
            continue
        try:
            for ffmpeg_exe in root.rglob("ffmpeg.exe"):
                os.environ["FFMPEG_LOCATION"] = str(ffmpeg_exe)
                os.environ["PATH"] = str(ffmpeg_exe.parent) + os.pathsep + os.environ.get("PATH", "")
                LOGGER.info("FFmpeg located after winget install: %s", ffmpeg_exe)
                return True
        except OSError:
            continue
    LOGGER.warning("winget reported success but ffmpeg binary was not located.")
    return False


def install_ffmpeg_via_imageio() -> bool:
    """Install imageio-ffmpeg and point yt-dlp at its bundled ffmpeg binary."""
    LOGGER.info("Installing imageio-ffmpeg as FFmpeg fallback...")
    if not run_pip_install(IMAGEIO_FFMPEG_PACKAGE):
        LOGGER.error("Failed to install imageio-ffmpeg.")
        return False
    try:
        import imageio_ffmpeg  # type: ignore
    except ImportError as exc:
        LOGGER.error("imageio-ffmpeg installed but not importable: %s", exc)
        return False
    ffmpeg_exe = imageio_ffmpeg.get_ffmpeg_exe()
    if not ffmpeg_exe or not Path(ffmpeg_exe).exists():
        LOGGER.error("imageio-ffmpeg did not expose a usable ffmpeg binary.")
        return False
    os.environ["FFMPEG_LOCATION"] = ffmpeg_exe
    os.environ["PATH"] = str(Path(ffmpeg_exe).parent) + os.pathsep + os.environ.get("PATH", "")
    LOGGER.info("FFmpeg located via imageio-ffmpeg: %s", ffmpeg_exe)
    return is_ffmpeg_available()


def ensure_ffmpeg() -> bool:
    """Ensure FFmpeg is available. Returns True on success."""
    if is_ffmpeg_available():
        LOGGER.info("FFmpeg already available.")
        return True

    LOGGER.info("FFmpeg not found. Attempting automatic installation...")
    if install_ffmpeg_via_winget():
        return True
    if install_ffmpeg_via_imageio():
        return True

    LOGGER.error("Automatic FFmpeg installation failed.")
    return False


def ensure_dependencies() -> bool:
    """Ensure yt-dlp and FFmpeg are both available. Returns True on success."""
    ok_yt = ensure_yt_dlp()
    ok_ff = ensure_ffmpeg()
    ensure_js_runtime()
    return ok_yt and ok_ff


# ---------------------------------------------------------------------------
# URL validation
# ---------------------------------------------------------------------------


def is_valid_youtube_url(url: str) -> bool:
    """Return True if url looks like a single YouTube video URL."""
    if not url or not isinstance(url, str):
        return False
    url = url.strip()
    if not YOUTUBE_URL_RE.match(url):
        return False
    # Reject playlist URLs explicitly.
    if "list=" in url:
        return False
    return True


# ---------------------------------------------------------------------------
# Filename handling
# ---------------------------------------------------------------------------


def sanitize_filename(name: str) -> str:
    """Sanitize a filename for Windows, preventing path traversal and illegal chars."""
    if not name:
        name = "video"
    # Strip path components to avoid traversal.
    name = name.replace("/", " ").replace("\\", " ")
    # Remove illegal Windows characters.
    for ch in ILLEGAL_FILENAME_CHARS:
        name = name.replace(ch, " ")
    # Collapse whitespace.
    name = re.sub(r"\s+", " ", name).strip()
    # Trim dots and spaces from ends (Windows disallows trailing dots/spaces).
    name = name.strip(". ")
    if not name:
        name = "video"
    # Reserve Windows device names.
    base = name.split(".")[0].upper()
    if base in RESERVED_WINDOWS_NAMES:
        name = "_" + name
    # Limit length to keep total path reasonable.
    if len(name) > 150:
        name = name[:150].rstrip(". ")
    return name


def finalize_output_filename(downloads_dir: Path, user_input: str, default_title: str) -> Path:
    """Determine the final output .mp4 path, avoiding silent overwrites."""
    name = user_input.strip() if user_input else default_title
    name = sanitize_filename(name)
    if not name.lower().endswith(".mp4"):
        name = name + ".mp4"
    # Avoid double extension like .mp4.mp4
    if name.lower().endswith(".mp4.mp4"):
        name = name[:-4]
    candidate = downloads_dir / name
    if not candidate.exists():
        return candidate
    # File exists: offer a numbered suffix instead of overwriting.
    stem = Path(name).stem
    suffix = Path(name).suffix
    counter = 1
    while True:
        new_name = f"{stem} ({counter}){suffix}"
        new_candidate = downloads_dir / new_name
        if not new_candidate.exists():
            LOGGER.info("File '%s' already exists. Saving as '%s'.", name, new_name)
            return new_candidate
        counter += 1
        if counter > 999:
            raise RuntimeError("Too many existing files with the same base name.")


# ---------------------------------------------------------------------------
# Metadata retrieval
# ---------------------------------------------------------------------------


class VideoInfo:
    """Holds metadata about a YouTube video."""

    def __init__(self, title: str, duration: Optional[int], formats: list[dict], webpage_url: str):
        self.title = title
        self.duration = duration
        self.formats = formats
        self.webpage_url = webpage_url

    @property
    def duration_str(self) -> str:
        if self.duration is None:
            return "unknown"
        minutes, seconds = divmod(int(self.duration), 60)
        hours, minutes = divmod(minutes, 60)
        if hours:
            return f"{hours}:{minutes:02d}:{seconds:02d}"
        return f"{minutes}:{seconds:02d}"

    def video_resolutions(self) -> list[str]:
        """Return sorted unique resolutions available for video streams."""
        resolutions: set[str] = set()
        for fmt in self.formats:
            if fmt.get("vcodec") and fmt.get("vcodec") != "none":
                height = fmt.get("height")
                if height:
                    resolutions.add(f"{height}p")
        # Include "best available" marker separately in UI.
        return sorted(resolutions, key=lambda r: int(r.replace("p", "")))


def fetch_video_info(url: str) -> Optional[VideoInfo]:
    """Fetch metadata for a YouTube URL using yt-dlp.

    Returns a VideoInfo instance or None if retrieval fails.
    """
    import yt_dlp  # noqa: PLC0415 - imported after dependency check

    ydl_opts = {
        "quiet": True,
        "no_warnings": True,
        "skip_download": True,
        "noplaylist": True,
    }
    try:
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(url, download=False)
    except Exception as exc:  # noqa: BLE001 - surface yt-dlp errors informatively
        LOGGER.error("Failed to retrieve video metadata: %s", exc)
        return None

    if not info:
        LOGGER.error("No metadata returned for the URL.")
        return None

    title = info.get("title") or "Unknown Title"
    duration = info.get("duration")
    formats = info.get("formats") or []
    webpage_url = info.get("webpage_url") or url

    LOGGER.info("Title: %s", title)
    LOGGER.info("Duration: %s", VideoInfo(title, duration, formats, webpage_url).duration_str)
    LOGGER.info("Available formats: %d", len(formats))

    return VideoInfo(title, duration, formats, webpage_url)


# ---------------------------------------------------------------------------
# Progress hook
# ---------------------------------------------------------------------------


class DownloadProgress:
    """Tracks and logs download progress."""

    def __init__(self) -> None:
        self.last_percent: Optional[float] = None

    def hook(self, d: dict) -> None:
        status = d.get("status")
        if status == "downloading":
            total = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
            downloaded = d.get("downloaded_bytes") or 0
            if total > 0:
                percent = downloaded / total * 100
                if self.last_percent is None or int(percent) > int(self.last_percent):
                    speed = d.get("speed")
                    speed_str = f"{speed / 1024 / 1024:.2f} MB/s" if speed else "N/A"
                    LOGGER.info("Downloading: %.1f%% (%s)", percent, speed_str)
                    self.last_percent = percent
            else:
                downloaded_mb = downloaded / 1024 / 1024
                LOGGER.info("Downloading: %.2f MB ...", downloaded_mb)
        elif status == "finished":
            LOGGER.info("Download finished. Processing...")
            self.last_percent = None


# ---------------------------------------------------------------------------
# Download execution
# ---------------------------------------------------------------------------


def build_ydl_opts(output_path: Path, resolution: Optional[str], ffmpeg_location: Optional[str],
                   js_runtime: Optional[str] = None) -> dict:
    """Build yt-dlp options for downloading and merging to MP4."""
    # Format selection: best video + best audio, merged by FFmpeg into MP4.
    if resolution and resolution.lower() != "best available":
        height = resolution.replace("p", "")
        # Prefer exact height, fall back to best available <= requested.
        video_format = f"bestvideo[height<={height}]+bestaudio/best[height<={height}]/best"
    else:
        video_format = "bestvideo+bestaudio/best"

    opts = {
        "format": video_format,
        "outtmpl": str(output_path.with_suffix("")),  # yt-dlp adds extension
        "merge_output_format": "mp4",
        "noplaylist": True,
        "progress_hooks": [DownloadProgress().hook],
        "retries": 10,
        "fragment_retries": 10,
        "continuedl": True,
        "nopart": False,
        "updatetime": False,
        # Use the android player client which tends to be less restricted, and
        # a browser-like User-Agent to avoid being flagged as a bot.
        "extractor_args": {"youtube": ["player_client=android"]},
        "http_headers": {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                          "(KHTML, like Gecko) Chrome/120.0 Safari/537.36",
        },
    }
    if ffmpeg_location:
        opts["ffmpeg_location"] = ffmpeg_location
    if js_runtime:
        opts["js_runtime"] = js_runtime
    return opts


def download_video(url: str, output_path: Path, resolution: Optional[str]) -> bool:
    """Download the video to output_path as MP4. Returns True on success."""
    import yt_dlp  # noqa: PLC0415

    ffmpeg_location = find_ffmpeg() or os.environ.get("FFMPEG_LOCATION")
    js_runtime = find_js_runtime()

    ydl_opts = build_ydl_opts(output_path, resolution, ffmpeg_location, js_runtime)

    try:
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            ydl.download([url])
    except yt_dlp.utils.DownloadError as exc:
        LOGGER.error("Download failed: %s", exc)
        return False
    except Exception as exc:  # noqa: BLE001
        LOGGER.error("Unexpected error during download: %s", exc)
        return False

    # yt-dlp may name the file with the actual container extension; find the mp4.
    expected = output_path
    if expected.exists():
        return True
    # Fallback: check for any file with the same stem in the directory.
    stem = output_path.stem
    for candidate in output_path.parent.iterdir():
        if candidate.stem == stem and candidate.suffix.lower() == ".mp4":
            LOGGER.info("Output file located: %s", candidate.name)
            return True
    LOGGER.error("Output MP4 file was not produced at %s", output_path)
    return False


# ---------------------------------------------------------------------------
# Output verification
# ---------------------------------------------------------------------------


def verify_mp4_file(file_path: Path) -> dict:
    """Verify an MP4 file using ffprobe. Returns a report dict."""
    report: dict = {
        "exists": False,
        "extension_mp4": False,
        "non_empty": False,
        "size_bytes": 0,
        "container_mp4": False,
        "has_video": False,
        "has_audio": False,
        "width": None,
        "height": None,
        "decodable": False,
        "duration": None,
    }

    if not file_path.exists():
        return report
    report["exists"] = True
    report["extension_mp4"] = file_path.suffix.lower() == ".mp4"
    report["size_bytes"] = file_path.stat().st_size
    report["non_empty"] = report["size_bytes"] > 0

    ffprobe = find_ffprobe()
    ffmpeg = find_ffmpeg() or os.environ.get("FFMPEG_LOCATION", "")
    if not ffprobe and not ffmpeg:
        LOGGER.warning("ffprobe/ffmpeg not available; skipping container/stream verification.")
        report["decodable"] = report["non_empty"]
        return report

    probe_output = ""
    try:
        if ffprobe:
            result = subprocess.run(
                [
                    ffprobe,
                    "-v", "error",
                    "-show_entries", "stream=codec_type,codec_name,width,height",
                    "-show_entries", "format=format_name,duration",
                    "-of", "default=noprint_wrappers=1",
                    str(file_path),
                ],
                capture_output=True,
                text=True,
                check=False,
                timeout=60,
            )
            probe_output = result.stdout
        elif ffmpeg:
            result = subprocess.run(
                [
                    ffmpeg,
                    "-v", "error",
                    "-i", str(file_path),
                    "-f", "null",
                    "-",
                ],
                capture_output=True,
                text=True,
                check=False,
                timeout=60,
            )
            probe_output = result.stderr
    except (OSError, subprocess.SubprocessError, subprocess.TimeoutExpired) as exc:
        LOGGER.error("Media probe failed: %s", exc)

    if probe_output:
        low = probe_output.lower()
        if "format_name=mov,mp4,m4a,3gp,3g2,mj2" in low or "format_name=mp4" in low or "mp4" in low:
            report["container_mp4"] = True
        if "codec_type=video" in low or "video:" in low:
            report["has_video"] = True
        if "codec_type=audio" in low or "audio:" in low:
            report["has_audio"] = True
        m = re.search(r"(?:width=|, )(\d+x\d+)", probe_output)
        if m:
            parts = m.group(1).split("x")
            if len(parts) == 2:
                report["width"] = int(parts[0])
                report["height"] = int(parts[1])
        else:
            m = re.search(r"width=(\d+)", probe_output)
            if m:
                report["width"] = int(m.group(1))
            m = re.search(r"height=(\d+)", probe_output)
            if m:
                report["height"] = int(m.group(1))
        m = re.search(r"duration=([\d.]+)|Duration: (\d+):(\d+):([\d.]+)", probe_output)
        if m:
            if m.group(1):
                report["duration"] = float(m.group(1))
            else:
                h, mm, s = int(m.group(2)), int(m.group(3)), float(m.group(4))
                report["duration"] = h * 3600 + mm * 60 + s

    # Decodability: decode a few frames to /dev/null.
    if report["has_video"] or report["has_audio"]:
        try:
            devnull = "NUL" if sys.platform == "win32" else "/dev/null"
            result = subprocess.run(
                [
                    find_ffmpeg() or os.environ.get("FFMPEG_LOCATION", ""),
                    "-v", "error",
                    "-i", str(file_path),
                    "-t", "15",
                    "-f", "null",
                    "-",
                ],
                capture_output=True,
                text=True,
                check=False,
                timeout=120,
            )
            report["decodable"] = result.returncode == 0
            if result.returncode != 0:
                LOGGER.debug("ffmpeg decode stderr: %s", result.stderr)
        except (OSError, subprocess.SubprocessError, subprocess.TimeoutExpired) as exc:
            LOGGER.error("Decoding test failed: %s", exc)
    else:
        report["decodable"] = False

    return report


# ---------------------------------------------------------------------------
# Interactive UI
# ---------------------------------------------------------------------------


def print_header() -> None:
    """Print the application header."""
    print("=" * 60)
    print(f"{APP_NAME}".center(60))
    print(APP_DESCRIPTION.center(60))
    print("=" * 60)


def prompt_url() -> str:
    """Prompt the user for a YouTube URL and validate it."""
    while True:
        try:
            url = input("\nMasukkan link video YouTube yang ingin diunduh: ").strip()
        except (EOFError, KeyboardInterrupt):
            print("\nDibatalkan oleh pengguna.")
            sys.exit(0)
        if not url:
            print("URL tidak boleh kosong. Silakan coba lagi.")
            continue
        if not is_valid_youtube_url(url):
            print("URL YouTube tidak valid. Masukkan link video YouTube (watch, shorts, youtu.be).")
            print("Playlist tidak didukung. Silakan coba lagi.")
            continue
        return url


def prompt_filename(default_title: str, downloads_dir: Path) -> Path:
    """Prompt for the output filename."""
    while True:
        try:
            name = input("Masukkan nama file hasil download: ").strip()
        except (EOFError, KeyboardInterrupt):
            print("\nDibatalkan oleh pengguna.")
            sys.exit(0)
        try:
            return finalize_output_filename(downloads_dir, name, default_title)
        except RuntimeError as exc:
            LOGGER.error("%s", exc)
            print("Gagal menentukan nama file. Silakan coba nama lain.")


def prompt_resolution(available: list[str]) -> Optional[str]:
    """Prompt the user to pick a resolution."""
    print("\nResolusi yang tersedia:")
    options = ["Best Available"] + available
    for idx, opt in enumerate(options, start=1):
        print(f"  {idx}. {opt}")

    while True:
        try:
            choice = input("Pilih resolusi (nomor): ").strip()
        except (EOFError, KeyboardInterrupt):
            print("\nDibatalkan oleh pengguna.")
            sys.exit(0)
        if not choice.isdigit():
            print("Masukkan nomor yang valid.")
            continue
        idx = int(choice)
        if 1 <= idx <= len(options):
            selected = options[idx - 1]
            if selected == "Best Available":
                return None
            return selected
        print("Pilihan di luar rentang. Silakan pilih nomor yang tersedia.")


def print_summary(title: str, output_path: Path, resolution: Optional[str], downloads_dir: Path) -> None:
    """Print the download configuration summary."""
    print("\n" + "-" * 60)
    print("RINGKASAN KONFIGURASI")
    print("-" * 60)
    print(f"Judul video     : {title}")
    print(f"Nama file       : {output_path.name}")
    print(f"Resolusi        : {resolution or 'Best Available'}")
    print(f"Format output   : MP4")
    print(f"Audio           : Included")
    print(f"Lokasi          : {downloads_dir.resolve()}")
    print("-" * 60)


# ---------------------------------------------------------------------------
# Main flow
# ---------------------------------------------------------------------------


def run_interactive() -> int:
    """Run the interactive download flow. Returns exit code."""
    print_header()

    while True:
        url = prompt_url()

        print("\nMengambil informasi video...")
        info = fetch_video_info(url)
        if info is None:
            print("Gagal mengambil metadata video. Periksa URL dan koneksi internet, lalu coba lagi.")
            continue

        print(f"\nJudul: {info.title}")
        print(f"Durasi: {info.duration_str}")
        resolutions = info.video_resolutions()
        if not resolutions:
            print("Tidak ada resolusi video yang tersedia untuk video ini.")
            continue

        downloads_dir = get_downloads_dir()
        output_path = prompt_filename(info.title, downloads_dir)
        # Informasi resolusi hanya ditampilkan di halaman pemilihan resolusi.
        resolution = prompt_resolution(resolutions)

        print_summary(info.title, output_path, resolution, downloads_dir)

        try:
            confirm = input("\nMulai download? (Y/n): ").strip().lower()
        except (EOFError, KeyboardInterrupt):
            print("\nDibatalkan oleh pengguna.")
            return 0
        if confirm and confirm not in ("y", "ya", ""):
            print("Download dibatalkan.")
            continue

        print("\nMemulai proses download...")
        success = download_video(url, output_path, resolution)
        if not success:
            print("\nDownload gagal. Periksa pesan error di atas dan coba lagi.")
            continue

        print("\n" + "=" * 60)
        print("DOWNLOAD SELESAI")
        print("=" * 60)
        print(f"File   : {output_path.name}")
        print(f"Lokasi : {output_path.resolve()}")
        print(f"Ukuran : {output_path.stat().st_size / 1024 / 1024:.2f} MB")

        # Verification
        report = verify_mp4_file(output_path)
        print("\nVerifikasi file:")
        print(f"  Ada               : {'YA' if report['exists'] else 'TIDAK'}")
        print(f"  Ekstensi .mp4     : {'YA' if report['extension_mp4'] else 'TIDAK'}")
        print(f"  Tidak kosong      : {'YA' if report['non_empty'] else 'TIDAK'}")
        print(f"  Ukuran            : {report['size_bytes'] / 1024 / 1024:.2f} MB")
        print(f"  Container MP4     : {'YA' if report['container_mp4'] else 'TIDAK / TIDAK DAPT DIPERIKSA'}")
        print(f"  Stream Video      : {'YA' if report['has_video'] else 'TIDAK'}")
        print(f"  Stream Audio      : {'YA' if report['has_audio'] else 'TIDAK'}")
        if report["width"] and report["height"]:
            print(f"  Resolusi aktual   : {report['width']}x{report['height']}")
        print(f"  Dapat didekode    : {'YA' if report['decodable'] else 'TIDAK / TIDAK DAPT DIPERIKSA'}")

        if report["exists"] and report["non_empty"] and report["extension_mp4"]:
            print("\nVideo berhasil diunduh dan disimpan.")
        else:
            print("\nHasil download mencurigakan. Periksa file secara manual.")

        # Looping: tanya apakah ingin mengunduh video lain.
        try:
            again = input("\nUnduh video lain? (Y/n): ").strip().lower()
        except (EOFError, KeyboardInterrupt):
            print("\nDibatalkan oleh pengguna.")
            break
        if again and again not in ("y", "ya", ""):
            print("\nTerima kasih telah menggunakan YouTube Video Downloader. Sampai jumpa!")
            break

    return 0


def main(argv: Optional[list[str]] = None) -> int:
    """Entry point for the CLI."""
    parser = argparse.ArgumentParser(description=APP_DESCRIPTION)
    parser.add_argument("-v", "--verbose", action="store_true", help="Enable verbose logging.")
    parser.add_argument("--skip-deps", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args(argv)

    # Pastikan stdout/stderr dapat mencetak karakter Unicode (mis. emoji di
    # judul video) tanpa crash pada console Windows (cp1252).
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, OSError, ValueError):
            pass

    setup_logging(verbose=args.verbose)

    if not args.skip_deps:
        LOGGER.info("Memeriksa dan menginstal dependency secara otomatis...")
        if not ensure_dependencies():
            LOGGER.error("Dependency instalasi gagal. Aplikasi tidak dapat melanjutkan.")
            print("\nGagal menginstal dependensi (yt-dlp dan/atau FFmpeg).")
            print("Pastikan koneksi internet tersedia dan coba lagi.")
            return 1

    return run_interactive()


if __name__ == "__main__":
    sys.exit(main())
