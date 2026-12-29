# YouTube Video Downloader (Python CLI)

A single-file Python CLI application that downloads YouTube videos as **MP4** (audio included via FFmpeg merge) into a local `downloads/` directory. Built for Windows (CMD & PowerShell), works on any project location.

## Features

- **CLI interface** – simple, structured, and informative terminal UI (Indonesian language).
- **URL validation** – accepts `youtube.com/watch`, `youtu.be`, and `youtube.com/shorts`; rejects playlists and arbitrary URLs.
- **Metadata retrieval** – title, duration, and available resolutions via yt-dlp.
- **Filename configuration** – custom name or original title; sanitized for Windows; no path traversal; auto `.mp4` extension; no double extensions; no silent overwrite (numbered suffix).
- **Resolution selection** – based on actual available resolutions, including "Best Available".
- **Auto download & merge** – video + audio downloaded and merged to MP4 via FFmpeg.
- **Progress bar** – download percentage shown.
- **Output verification** – container, video/audio streams, resolution, and decode check via ffprobe/ffmpeg.
- **Automatic dependency installation** – `yt-dlp` (pip), FFmpeg (winget → imageio-ffmpeg fallback), and a JavaScript runtime (node via winget) are installed automatically if missing.
- **Error handling** – invalid URL, unavailable/private video, network failure, FFmpeg missing, duplicate filenames, Ctrl+C, merge failure, etc.

## Requirements

- Python 3.8+
- Windows 10/11 (CMD or PowerShell)
- Internet connection

## Usage

```powershell
python youtube_downloader.py
```

1. Paste a YouTube video link.
2. Enter the output filename (leave blank to use the video title).
3. Choose a resolution (or "Best Available").
4. Confirm and wait for download + verification.

All downloads are saved to `[PROJECT_ROOT]/downloads/` (created automatically).

## Dependencies (installed automatically)

- `yt-dlp` – video extraction/downloading
- `imageio-ffmpeg` – FFmpeg binary fallback
- FFmpeg – via winget (`Gyan.FFmpeg`) or imageio-ffmpeg
- Node.js – via winget (`OpenJS.NodeJS`) as yt-dlp JavaScript runtime

## Project Structure

```
yt-downloader/
├── main.py   # Main CLI application (single file)
├── downloads/   # Created automatically at runtime (gitignored)
├── .gitignore
├── LICENSE
└── README.md
```

## License

MIT License. See `LICENSE`.

## Open Source Safety

- No hardcoded paths tied to a specific computer.
- No secrets, keys, or credentials.
- Installs dependencies only from trusted sources (PyPI, winget/Microsoft).
- Does not bypass DRM, authentication, or access restrictions.
- Download only content you have the right to download, in compliance with YouTube's terms.
