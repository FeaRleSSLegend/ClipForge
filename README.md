# ClipForge

**Turn a long video into ranked, captioned shorts that are ready to post.**

Paste a YouTube link (or upload a sermon, stream or podcast). ClipForge transcribes it, listens for laughter and energy, finds the moments with the strongest hooks, ranks them, and frames each one for a phone screen: it follows the speaker, splits two people, stacks a facecam over gameplay, or puts a streamer's webcam above the chess board. It runs on your own computer, and can be hosted for other people with accounts and guest limits.

![The editor: ranked clips on the left, a live phone preview in the middle, style controls on the right](docs/screenshots/editor.png)

<table>
<tr>
<td width="62%"><img src="docs/screenshots/home.png" alt="Home page: paste a link or upload a file"></td>
<td><img src="docs/screenshots/mobile.png" alt="The home page on a phone"></td>
</tr>
<tr>
<td><img src="docs/screenshots/signup.png" alt="Create an account"></td>
<td><img src="docs/screenshots/captions.png" alt="Caption styles"></td>
</tr>
</table>

## Features

- **Finds the moments worth posting.** Every candidate starts and ends on a full sentence and is graded for Hook, Flow, Value, Pace and Trend: questions, bold claims, laughter and applause, loudness, story payoffs, YouTube's "Most replayed" data. Each clip shows why it scored well.
- **Frames for a phone automatically,** shot by shot:

  | On screen | Layout |
  |---|---|
  | One person | Follows the face like a camera operator: locked when they stand still, a smooth pan when they move |
  | Two people | Split screen, or cuts to whoever is talking (lip movement matched to the transcript) |
  | Reaction video | The clip being watched on top, the host below |
  | Gameplay with a facecam | Facecam on top, gameplay below |
  | Stream with a webcam box (chess, coding, tutorials) | Webcam on top, the board or screen below, captions underneath |
  | Gameplay, no facecam | Steady centre crop, no jumping on scoreboards |
  | Slides, scripture, posts | The whole frame over a blurred copy |

- **Captions that fit:** six animated styles with word-by-word highlight, measured with the real font so lines never run off the screen.
- **Edits like OpusClip or Submagic:** smooth push-in zooms with a whoosh, jump cuts that remove pauses and "um"s (never through a laugh), an optional hook title, "tease the best moment first", colour grades, background music that ducks under speech, noise clean-up, logo watermark, and a ready-to-paste caption with hashtags for every clip.
- **Content types:** General, Podcast, Gaming and **Sermon / church** (faith hooks score higher; worship-music stretches are pushed down). Auto-detected from the title.
- **Accounts:** people can sign up, or try it as a guest with daily limits. The first account on a server is the admin.
- Optional **AI editor** (Ollama, Claude or OpenAI) re-grades the top clips and writes punchier hooks.

## Download (Windows)

Grab **ClipForge-Setup.exe** from the [latest release](https://github.com/FeaRleSSLegend/ClipForge/releases/latest), run it, and open ClipForge from the Start menu. Nothing else to install: ffmpeg and everything it needs come inside.
Your videos are processed on your own computer and never uploaded anywhere. Projects are kept in `%LOCALAPPDATA%\ClipForge`.
Have an NVIDIA GPU? Open **Settings → Download GPU pack** once (about 1.3 GB) for roughly 10x faster transcription.

## Run from source (Windows)

1. Install [Python 3.11+](https://www.python.org/downloads/).
2. Double-click **`setup.bat`** once. It creates a virtual environment, installs the Python packages, and installs ffmpeg and Deno with winget if they're missing.
3. Double-click **`run.bat`**. Your browser opens at http://127.0.0.1:8765.
4. Paste a link or click **Upload a file**, then **Find clips**.

Have an NVIDIA GPU? Run **`setup_gpu.bat`** once; transcription gets about 10x faster.
The first video downloads the speech model (about 460 MB), then it's cached.

## Quick start (macOS / Linux)

```bash
# needs Python 3.11+ and ffmpeg (with libass), e.g. `brew install ffmpeg` or `sudo apt install ffmpeg`
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt mediapipe
python server.py
```

## Building the installer

```
build_windows.bat
```
It creates a build environment, downloads ffmpeg and Deno, freezes the app with PyInstaller and, if [Inno Setup](https://jrsoftware.org/isinfo.php) is installed (`winget install JRSoftware.InnoSetup`), makes `dist\ClipForge-Setup-<version>.exe`.
Before a release, set the version, feedback link and (optional) PostHog key in `engine/appinfo.py`, then attach the installer to a GitHub release tagged `v<version>`. Installed copies check that release page and offer the update.

`run_desktop.bat` opens the source version in its own window instead of the browser.

## Privacy and usage stats

ClipForge never uploads your videos, titles, links or transcripts. If a PostHog key is set in `engine/appinfo.py`, the app asks once, on first launch, whether to send **anonymous** usage numbers (app opened, video length in minutes, how long analysis took, clips rendered, OS and whether a GPU is present) tagged with a random install id. Saying no sends nothing, and it can be changed any time in Settings. See `engine/telemetry.py` for exactly what is sent.

## Configuration

Everything works without configuration. To change how the server runs, copy **`.env.example`** to **`.env`** and edit it (the file is ignored by git):

| Variable | What it does |
|---|---|
| `CLIPFORGE_MODE` | `local` (default): no sign-in, no limits. `hosted`: accounts and limited guests |
| `CLIPFORGE_HOST`, `CLIPFORGE_PORT` | Where the server listens (default `127.0.0.1:8765`) |
| `CLIPFORGE_HOME` | Where projects, renders, accounts and settings are stored (default `./workspace`) |
| `CLIPFORGE_COOKIES_FILE`, `CLIPFORGE_PROXY` | Help YouTube downloads from a server |
| `ANTHROPIC_API_KEY`, `OPENAI_API_KEY` | Optional AI editor (can also be set in Settings) |

Usage limits for guests and accounts live in `workspace/config.json`; see [deploy/README.md](deploy/README.md#accounts-and-limits).
`run_hosted.bat` starts ClipForge in hosted mode on your own computer so you can try the account flow.

## Hosting

ClipForge is one Python server that also serves the web page, so hosting means running one machine.
[deploy/README.md](deploy/README.md) walks through AWS EC2 with or without a GPU, including a setup script that installs everything, keeps the server running and gets a free HTTPS certificate. Note that YouTube often blocks downloads from cloud servers; uploads always work.

## How it works

```
link or file ─► audio first (yt-dlp), video downloads in the background
            ─► transcript with word timings (faster-whisper, batched)
            ─► listen: loudness, excitement, laughter, applause, music (YAMNet + acoustic detector)
            ─► score sentence-aligned windows ─► top clips, ranked, no overlaps
            ─► framing per shot (YuNet faces, lip-sync speaker detection, inset and webcam-box detection)
            ─► render with ffmpeg + libass: reframe, zooms, captions, hook, grade, -14 LUFS audio
```

The live preview in the browser draws the same layout maths as the renderer, so what you see is what you get (zooms and exact colour are applied at render time).

### Command line

```bash
python cli.py "https://youtube.com/watch?v=..." --top 5 --style neon --grade cinematic --teaser
python cli.py path/to/talk.mp4 --list
```

## Project layout

```
engine/    ingest  transcribe  audio  vision  moments  fx  captions  grade  render  llm  pipeline  auth
web/       index.html  app.js  style.css          (plain HTML/JS, no build step)
server.py  FastAPI server and API
desktop.py the desktop app: runs the server and shows it in its own window
packaging/ PyInstaller recipe, Inno Setup installer script, app icon
cli.py     command-line version
deploy/    EC2 setup script, Caddy config, hosting guide
tests/     synthetic test-video generator used during development
```

## Troubleshooting

- **"Sign in to confirm you're not a bot" from YouTube:** in Settings, set *Use cookies from browser* to a browser where you're signed in to YouTube, or download the video and upload it.
- **Downloads start failing:** YouTube changes often; `run.bat` updates yt-dlp on every start.
- **Captions shows red in the status menu:** your ffmpeg has no subtitle support. On Windows run `winget install Gyan.FFmpeg`.
- **Slow transcription:** choose *Fast* under Options, or run `setup_gpu.bat`.

## Credits

Built on [faster-whisper](https://github.com/SYSTRAN/faster-whisper), [yt-dlp](https://github.com/yt-dlp/yt-dlp), [FFmpeg](https://ffmpeg.org/) and libass, [OpenCV](https://opencv.org/) with the YuNet face detector, [MediaPipe](https://ai.google.dev/edge/mediapipe) with YAMNet, and [FastAPI](https://fastapi.tiangolo.com/).
Caption fonts (Anton, Bebas Neue, Luckiest Guy, Montserrat) are under the SIL Open Font License; see `engine/fonts/FONTS-LICENSE.txt`.
The screenshots use a synthetic test video with a public-domain NASA portrait.
