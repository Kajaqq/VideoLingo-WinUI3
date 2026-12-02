# VideoLingo for Windows (WinUI 3)

A native Windows 11 front end for VideoLingo. It covers the subtitle workflow: input → speech
recognition → translation → subtitle files and the subtitle video. Dubbing is not part of this
version; use the Streamlit page for it.

The app does no processing itself. It starts the local API server (`api.py`) of a VideoLingo
checkout, talks to it over HTTP and Server-Sent Events, and stops it when it closes. The API is
described in [`docs/api.md`](../docs/api.md).

## Layout

```
desktop/
  VideoLingo.Desktop.sln
  src/VideoLingo.Client/          API client, event stream, SRT parser, settings document (no UI)
  src/VideoLingo.Desktop/         WinUI 3 app (unpackaged, self-contained)
  tests/VideoLingo.Client.Tests/  xUnit tests for the client, no Python needed
```

## Requirements

- Windows 10 version 2004 or later (Windows 11 for the Mica backdrop), x64.
- To build: the .NET 10 SDK. Visual Studio is optional; the Windows App SDK comes from NuGet.
- To run: a VideoLingo checkout with its Python environment installed (`uv run start.py` once).
  The published app needs no .NET or Windows App SDK installation.

## Build, test, run

```powershell
dotnet build desktop/src/VideoLingo.Desktop
dotnet test desktop/tests/VideoLingo.Client.Tests
desktop/src/VideoLingo.Desktop/bin/Debug/net10.0-windows10.0.19041.0/win-x64/VideoLingo.exe
```

## Publish

```powershell
dotnet publish desktop/src/VideoLingo.Desktop -p:PublishProfile=win-x64
```

The result is a self-contained folder in `desktop/publish/win-x64/` (about 280 MB) that can be
copied anywhere. Start `VideoLingo.exe`. The project adds `VideoLingo.pri` to that folder after
publishing, because an unpackaged publish leaves it out and the app does not start without it.

To build a release zip with the native AOT app and the Python backend beside it:

```powershell
scripts/build_desktop_zip.ps1
```

It publishes with the `win-x64-aot` profile and writes `dist/VideoLingo-win-x64-aot.zip`, which holds
`VideoLingo/VideoLingo.exe` and the backend's git-tracked files in `VideoLingo/videolingo/`
(without `desktop/` and `tests/`). Add `-SkipPublish` to zip an existing publish folder. The AOT
app needs the Windows App SDK runtime installed; the backend's environment is installed on first
start.

## First-start setup

On the first start the app opens a setup wizard over its blurred window before it starts the backend
(`Controls/SetupWizard.xaml`, `Services/SetupService.cs`):

1. **Your system:** finds the VideoLingo folder (with a folder picker when it is missing), finds `uv`
   on PATH, in the user and machine PATH from the registry, or in `%USERPROFILE%\.local\bin`,
   `%USERPROFILE%\.cargo\bin` and the winget links folder. When uv is missing, **Install uv** runs
   Astral's installer (`irm https://astral.sh/uv/install.ps1 | iex`) in a hidden PowerShell, with its
   output on the Log page. It also reads the NVIDIA GPU with
   `nvidia-smi --query-gpu=name,compute_cap,driver_version`.
2. **Optional features:** local speech recognition (`--local-asr`), WhisperX (`--whisperx`, which includes
   local ASR) and Demucs (`--demucs`). The PyTorch build follows the GPU's compute capability:
   `--torch cu128` for 7.0 (Volta) and newer, `--torch cu126` for 5.0 to 6.x (Maxwell and Pascal, which
   PyTorch 2.8's cu128 wheels dropped), and `--torch cpu` without a usable NVIDIA GPU, with a warning that
   local recognition runs on the CPU and can be much slower. A driver older than CUDA's minimum (570.65
   for 12.8, 560.76 for 12.6) gets an update hint. Any NVIDIA GPU can still switch CUDA on.
3. **Installing:** `uv run start.py --install [extras] --torch cu128|cu126|cpu` through `BackendHost`, which always
   runs it here (also when the environment already passes the check) and then starts the backend. The
   output is shown in the wizard.
4. **Done:** says which settings switch the installed features on. The wizard never writes `config.yaml`.

Finishing or **Skip setup** sets `SetupCompleted` in the app settings; until then the wizard opens on
every start. Run it again from Settings → Setup wizard, or start the app with `--setup`. With a custom
Python (`VIDEOLINGO_PYTHON` or the Python setting) the wizard installs nothing and just starts it.

## How the app finds and runs the backend

- **Repository:** the folder set under Settings → Backend. When none is set, the app looks for
  `start.py` and `api.py` in a `videolingo` folder next to `VideoLingo.exe` (the release zip's
  layout), then in the folders above `VideoLingo.exe`. If it finds none, a banner
  asks for the folder.
- **Start:** `uv run start.py --check`, then `uv run start.py --api --port 0`. The server picks
  a free port and prints `VIDEOLINGO_API_READY port=N`. The app then checks `GET /health` for API
  level 2 or newer. If the check fails (no environment, out of date, or no `config.yaml`), a
  banner offers **Install**: it runs `uv run start.py --install` in the app, switches to the Log
  page so its output is visible, and starts the backend once the install and a second check succeed. The install creates
  `config.yaml` from `config.yaml.example` when it is missing.
- **Python override:** set `VIDEOLINGO_PYTHON` to a Python executable (or set the Python path
  in the app settings) to skip `uv` and run `api.py --port 0` with it directly.
- **Security:** each start uses a random `VIDEOLINGO_API_TOKEN`, and the server accepts only
  local host names.
- **Lifetime:** the backend runs in a Windows job object, so it never outlives the app. On close
  the app asks it to shut down (`POST /shutdown`) and kills it if that fails.
- **Logs:** the backend's console output is on the Log page. App settings are kept in
  `%LOCALAPPDATA%\VideoLingo.Desktop\settings.json`.

## Pages

| Page | What it does |
|---|---|
| Project | Shows the current input. Opens a video or audio file, a URL (yt-dlp) or an SRT; optional own subtitles. Archives or replaces existing output. |
| Process | Generate subtitles or transcribe only, with steps, progress, live log, Pause/Resume/Stop/Retry, and the LLM cost of the run when the server reports it (OpenRouter). |
| Review | Edits the terminology and the translated lines at the two pause checkpoints, then continues. |
| Results | Plays the input with the bilingual, translation or source subtitles, with a cue list that follows playback. Also saves a track as SRT, opens the subtitle video and the output folder, and archives. |
| Settings | LLM, recognition, translation and subtitle settings, saved to `config.yaml` through `PATCH /settings`. With an OpenRouter base URL: model prices, remaining credit, and fallback models, provider order, data collection and reasoning effort. |

Settings are written through the API, which keeps the comments in `config.yaml`. If the file
changed in the meantime (for example from the Streamlit page), the save is refused and the app
reloads it.

## Strings

All UI text is in `src/VideoLingo.Desktop/Strings/en-US/Resources.resw`, referenced with `x:Uid`
in XAML or `Loc.Get` in code. To add a language, copy the folder (for example `Strings/de-DE/`)
and translate the values. Step labels and pause messages come from the backend in English.
