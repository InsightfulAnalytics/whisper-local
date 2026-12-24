# Changelog

History inherited from upstream [`whisper-key-local`](https://github.com/PinW/whisper-key-local). Format based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added
- **`right_alt` as a Windows hotkey.** Set `hotkey.recording_hotkey: right_alt` to hold the right
  Alt key to dictate. It also works on layouts where that key is AltGr (US-International and most
  European ones), which send Ctrl with it.
- **Remote transcription on the home network.** Dictate on a laptop and transcribe on a home
  server: with `whisper.remote.enabled`, each recording goes to a `whisper-local --serve` server
  and the text comes back to paste. The client refuses public server addresses, and before
  sending audio it has the server sign a random nonce with the shared key
  (`WHISPER_LOCAL_API_KEY`), so a different machine at the same address on another network gets
  nothing. Away from home it transcribes locally, skipping the server for `retry_after` seconds
  so each recording does not wait out a timeout. Setup guide: `docs/remote-transcription.md`.
- **`--serve` hardening.** Any non-loopback host now requires `WHISPER_LOCAL_API_KEY`;
  transcription requests without the matching bearer token get 401. New
  `GET /v1/whisper-local/identity` endpoint for the client's identity check.
  `packaging/linux/whisper-local-server.service` runs the server at boot.
- **Omarchy bar widget.** A microphone icon in the top bar opens a panel with the last three
  dictations at the top and the app's whole tray menu below, wide and tall enough that no label
  is cut short and nothing scrolls. Up and Down move a cursor, C (or Enter) copies the dictation
  under it, Right and Left walk in and out of submenus, and right-clicking the icon copies the
  newest dictation. Dictations come from `transcripts.jsonl`, so copying works while the app is
  down; the icon dims then and the panel offers to start it. `install.sh` links it as
  `whisper-local.panel` (`packaging/linux/omarchy-widget/`).
- **Transcript fidelity guards.** A dictation quality audit found three ways the app could
  deliver words you did not say. All three are now guarded:
  - The LLM polish stage replaced the transcript with whatever the model returned, with no
    check and success logged only at DEBUG. A 3B quantised model routinely paraphrases or
    truncates, and one 44-character sentence was delivered as "Jax". Polish output is now
    compared word by word with the input and rejected if it deletes, adds or changes any
    spoken word. Punctuation, casing, filler sounds (um, uh, er) and a word said twice by
    mistake are the only things it may change. Every rejection is logged at WARNING. A
    length and similarity threshold was tried first and let small edits through: on 65
    real dictations it delivered 25 polishes that had dropped or changed words ("I notice
    that ...", "So I don't need" to "I don't need", "is only have" to "only has").
  - The default polish prompt now asks for only what the guard accepts and names the
    deletions it allows. A prompt that also asks to fix grammar or remove false starts
    mostly produces output the guard throws away: 43 of 46 changed outputs on that test.
  - `postprocess.strip_filler_words` deleted the ordinary English words "like" and
    "you know" on sight, turning "I would like to see" into "I would to see". They are now
    removed only when fenced by commas on both sides ("so, like, we shipped it"). "um" and
    "uh" are still always removed.
  - `transcripts.jsonl` stored the post-processed text as if it were the transcription. It
    now also carries a `raw` field with the pre-postprocess Whisper output, written only when
    post-processing changed something.
- **`audio.debug_save_wav`** (default off) writes the exact 16 kHz mono audio Whisper was fed
  to `%APPDATA%/whisperkey/debug-audio/`, twice per recording: `-raw` before trimming and
  `-fed` after. There was previously no way to save the audio, so a bad transcription could
  not be traced back to what was captured. No rotation and no size cap: turn it back off.
- **`audio.trim_long_pauses`** makes interior-pause splicing a setting. See Changed.
- **`--doctor` reports GPU and precision.** A new GPU section prints the CUDA device count,
  the configured `compute_type` and the set CTranslate2 actually supports, and warns when a
  GPU is present but unused or the requested precision will be substituted. The
  Configuration section now prints `compute_type` alongside model and device, which is how a
  stale CPU-era `int8` on a CUDA machine went unnoticed.
- **`--doctor` checks Windows microphone enhancements.** Endpoint DSP sits upstream of
  anything the app can change and is tuned for call intelligibility, not speech recognition.
  The check reads `PKEY_AudioEndpoint_Disable_SysFx` and warns when enhancements are still on
  for the microphone actually in use.

- **Claude backend for AI polish** (`postprocess.llm.provider: claude`). The same setting
  drives transcript polish, transforms, and the rephrase hotkey, so one switch moves all
  three between a local Ollama model and Claude (`claude-haiku-4-5` by default). Needs
  `pip install "whisper-local[claude]"` and an API key — `ANTHROPIC_API_KEY` preferred over
  `postprocess.llm.claude_api_key`, which is redacted from `--bundle-logs`. `--doctor` probes
  the configured backend. Off by default; `provider: ollama` stays fully offline.

- **Correction learning.** The history window gains *"Fix this everywhere…"*, which turns a
  misrecognition into a persistent correction (`postprocess.replacements`), and *"Suggest
  hotwords"*, which mines your own transcript history for frequently-used proper nouns and
  offers them for the dictionary. Corrections hot-reload, so a fix applies on the next
  dictation. New module `corrections.py`.
- **Deterministic smart formatting** (`postprocess.smart_formatting`) — times (`3 p.m.` →
  `3 PM`), spoken emails, and spoken URLs, offline with no LLM. Each sub-toggle off by default.
- **Voice editing** (`postprocess.voice_editing`) — say "scratch that" (or "delete that" /
  "strike that") to erase back to the start of the current sentence. Off by default.
- Settings window checkboxes for all of the above.

### Changed
- **The chosen microphone is saved by name.** `audio.input_device` used to hold a PortAudio
  device number, which changes as devices come and go, so a saved choice could end up on another
  device, even a speaker loopback. It now holds the name. The named microphone is used whenever it
  is connected, including when it is plugged in after the app starts; the system default stands in
  until then. A number left in `user_settings.yaml` is ignored with a warning: pick the microphone
  again from the tray.
- **The hotkey cheat sheet shows Hyprland's keys on Linux.** Linux never binds the app's own
  hotkey settings, so the sheet listed keys that did nothing. It now reads the live dictation
  bindings from Hyprland (Omarchy's and `shortcuts.lua`), shows push-to-talk as one "Hold" row,
  and leaves out transform hotkeys, which Linux does not bind. Descriptions wrap instead of
  running off the window's edge.
- **Interior-pause splicing is now off by default** (`audio.trim_long_pauses: false`).
  It replaced silences longer than 2s with a 0.4s stub, cutting the middle out of a recording
  before Whisper saw it. Whisper decodes from context, so the words either side of each cut
  are the ones at risk. When enabled, its silence gate is now derived from each recording's
  own noise floor instead of a fixed 0.005 RMS: a microphone whose endpoint DSP holds the
  signal tens of dB down previously had all of its speech read as silence and spliced away.
  The absolute constant is now a ceiling, so the derived value can only ever cut less.
- **The recording log line reports what was actually removed.** It previously claimed
  "mid-pauses + trailing silence trimmed" on every recording whether or not anything was cut.
  It now prints the captured duration, the seconds spliced out, the number of interior cuts,
  and the seconds of trailing silence trimmed, so interior word loss is distinguishable from
  a harmless trailing trim.
- **Profiles no longer override `whisper.model`.** The dictation and notes profiles shipped
  `model: base`, and activating a profile persists its overrides, so one tray click silently
  downgraded a large model and kept it that way. Profiles set behaviour, not the model.
- **`postprocess.ollama` is now `postprocess.llm`** — the block configures both backends.
  Ollama keys are unchanged; Claude adds `claude_model`, `claude_timeout`, `claude_max_tokens`,
  `claude_api_key`. An old block is carried over on load with a warning; rename it in
  `user_settings.yaml`.

### Fixed
- **A GPU without cuBLAS froze the first dictation.** The model loads on CUDA without the
  `nvidia-cublas-cu12` runtime, so startup looked normal; the load-time warm-up decode then failed
  and was logged at DEBUG, and every decode after that hung in `WhisperModel.encode`. A failed
  warm-up now stops the load, so on CUDA the existing GPU recovery prompt offers a GPU reinstall
  or a CPU fallback.
- **No false "Microphone lost" at startup on Windows.** The first attempt to open the microphone
  fails on each launch and the immediate retry works. Only a repeated failure is announced now.
- **Tray > Restart closed the app on Windows and never reopened it.** It relaunched `argv[0]` as
  a script, but the installed launcher reports that path without its `.exe`, so Python failed with
  "can't open file" after the old instance had already quit. It now runs the app's module.
- **Tray windows that ignored clicks, and CLI windows that vanished.** The running app already
  owns a Tk interpreter (the level pill), and a window opened from the tray made a second one on
  another thread: it drew and took typing, but buttons and key bindings never reached Python, so
  "Add word to dictionary..." saved nothing. That dialog and the hotkey cheat sheet now open in
  their own process, as the history and settings windows already did. `--history` and
  `--cheat-sheet` ran their window on a daemon thread and exited half a second later, taking the
  window with them; they now stay open until closed.
- **A Hyprland reload could freeze the whole desktop.** `shortcuts.lua` started the key
  bridge with `io.popen`, and a reload closes that handle, which waits for the started process
  to exit. The bridge exits only at end of input, but every process Hyprland launched after it
  inherited a copy of the pipe, so after a theme change on 2026-11-22 Hyprland waited for ever
  and took input and drawing with it. The popen'd shell now starts the bridge in the background
  and returns at once, and each new bridge retires the one it replaces (one PID file per
  Hyprland instance), first unblocking the SIGTERM that Hyprland's signal mask blocks.
- **An unreachable Ollama endpoint stalled every dictation for about 21 seconds.** The
  polish call used one timeout for both connecting and waiting for the reply, so it had to
  be long enough for a cold model load (`timeout: 60`). Against an address that no longer
  answered (a LAN server whose DHCP lease changed) each dictation sat through Windows' full
  TCP connect retry before falling back to the raw text. Connecting now has its own
  `postprocess.llm.connect_timeout` (default 2s), the reply keeps `timeout`, and the
  warning names the host it could not reach.
- **Quiet stretches were transcribed as invented text.** Holding the key after you stop
  talking fed seconds of room tone to Whisper, which decoded it anyway: with hotwords set it
  recited the hotword list on a loop ("Power BI, Microsoft Fabric, DAX, TMDL, PBIP, DAX,
  TMDL, ..."), otherwise stock phrases. The TEN VAD precheck could not stop it, because it
  only asks whether the recording holds any speech. faster-whisper's Silero `vad_filter` now
  removes silences over 2s before decoding (new `whisper.vad_filter`, default on; also a
  Settings checkbox). Reproduced with 9s of speech plus 25s of -55 dBFS room tone: the exact
  267-character loop without the filter, the clean 143-character sentence with it, decoded in
  0.6s instead of 3.9s. faster_whisper backend only.
- **The hotword loop still got through with `vad_filter` on.** A 70s dictation on
  2026-10-19 ended in the same recital after a pause, with the filter having removed 18s of
  silence: it keeps gaps under 2s, pads speech by 400ms and passes noise it scores as speech.
  The engine now cuts any run of four or more hotwords that repeats one of them, which a
  recital always does and a spoken list of tools does not. Across all 1,111 logged
  transcripts it changes only the three real loops. faster_whisper backend only.
- **Switching audio device leaked a capture thread.** `_execute_audio_device_change` replaced
  `self.audio_recorder` without shutting the old one down, leaving its capture thread running
  with an open InputStream on the previous device. The WASAPI host fallback makes device
  switches routine rather than rare, so this accumulated across a session.
- **`--doctor` reported the wrong microphone.** It probed `sd.query_devices(kind='input')`,
  the OS default, which on Windows is the MME copy of the device. The app opens the configured
  host API's default instead, so both the device name and the sample rate were wrong. Doctor
  now resolves the device the same way the app does.
- **PortAudio callback status is counted, not logged.** The audio callback called
  `logger.debug` on every status flag. A rotating-file write on the realtime thread causes the
  very input overflow it is reporting, and at 62 callbacks per second it floods the log.
  Overflows are now counted on the callback thread and reported once at stop, with actual
  sample loss distinguished from other status flags.
- **The requested compute type is logged at model load**, along with the type CTranslate2
  resolved it to, which are not always the same ("int8" on CUDA is really int8_float16).
  The startup line was printed to a console that scrolls away and never written to `app.log`.
- **Long dictations froze for seconds during post-processing.** The inline-formatting absorb
  pass was O(n²): once earlier cues had turned the text mostly into punctuation, the regex
  re-scanned a long leading `[ \t,.]*` run from every start position. Rewritten as linear
  find-then-expand — 6.5s → 0.004s on an 18k-char transcript. Behaviour proven unchanged by a
  4,000-case differential test against the old implementation; a perf test guards the
  complexity. Voice editing uses the same linear approach rather than a lazy leading scan.
- A scalar where a mapping/list belongs in `user_settings.yaml` (`ollama: true`,
  `smart_formatting: true`, a stringy `replacements:`) raised `AttributeError` mid-pipeline and
  lost the dictation. All three sections are shape-checked and degrade to "feature off".
- Post-processing that legitimately empties the text (e.g. "scratch that" erasing the whole
  utterance) no longer delivers an empty string — which with auto-enter would just press Enter
  into the focused field.
- The standalone `.exe` and autostart launch windowless, so the "already running but
  unresponsive" message went to a console nobody could see and the app appeared to close
  silently. It now shows a dialog when no console is attached.

*Ported from [drajb/whisper-local](https://github.com/drajb/whisper-local) v0.16.0–v0.16.1.*

## [0.15.2]

Hardening release from first-round field testing on a fresh Windows 10 PC.

### Fixed
- **Silent crash at "Loading Whisper AI model" on older Windows installs.**
  A Visual C++ runtime older than 14.40 (`MSVCP140.dll`, exception
  `0xc0000005` in Event Viewer) hard-kills the process with no Python
  traceback — the Whisper engine is built with MSVC 17.10+ whose `std::mutex`
  needs the newer runtime. The app now checks the DLL version at startup and
  prints the fix (install the latest
  [vc_redist.x64.exe](https://aka.ms/vs/17/release/vc_redist.x64.exe))
  instead of vanishing; `--doctor` gained a "VC++ runtime" check.
- **No microphone now says so.** Starting with no default input device used
  to dump `PortAudioError: Error querying device -1`, then crash again in
  shutdown (`NoneType.get_recording_status`), burying the real cause. It now
  exits with "No microphone found — connect or enable one and relaunch", and
  shutdown tolerates partially-initialized components.
- **Fatal startup errors keep the console open** on interactive launches, so
  double-click users can actually read them.
- **`whisper-local.cmd` (source launcher) fails loudly without Python** —
  prints install options and pauses instead of flashing a window. Line
  endings pinned CRLF via `.gitattributes` (cmd.exe misparses LF batch files).

### Changed
- **Install instructions need no Git and state prerequisites.** README/docs
  now use `pip install <github archive .zip>` (works with plain Python — no
  Git), link the `.exe` download directly (the green "Code" button is not the
  app!), spell out the Python 3.11+ / PATH prerequisite, and document that
  the `.exe` is a portable app. Troubleshooting gained rows for the
  ZIP-download trap, missing `pip`, quoted-command PowerShell no-ops, and the
  MSVC runtime crash signature.

## [0.15.1]

First release from the `InsightfulAnalytics/whisper-local` fork.

### Added
- **Ollama polish + GPU config tuning** — fixes for the local-LLM cleanup path
  and CUDA device selection when running as a local Wispr Flow replacement.

### Fixed
- **Settings window comboboxes were unreadable** (dark text on the clam theme's
  light-grey readonly background) — Model / Language / Recording mode / Compute
  device / Compute type now render light-on-dark, and the dropdown lists match
  the dark theme.

### Changed
- **Repo rebrand:** all links, templates, and runtime URLs (including the
  opt-in update check) now point at `InsightfulAnalytics/whisper-local`.
- **No PyPI publishing from this fork** — the `whisper-local` PyPI name belongs
  to the upstream fork parent. Install via the standalone `.exe` or
  `pip install git+https://github.com/InsightfulAnalytics/whisper-local.git`.
  Optional features install their dependency directly (`pip install
  noisereduce` / `pip install pywhispercpp`) instead of package extras.
- macOS autostart LaunchAgent label renamed to
  `com.insightfulanalytics.whisper-local`.

## [0.15.0]

### Added
- **Formatting changes now apply on your next dictation — no restart needed.**
  Editing the post-processing section (inline formatting, filler-word stripping,
  cue-word phrases) in `user_settings.yaml` or the settings window used to require
  a full app restart. The config now hot-reloads that section on file change, so
  tweaks to how your speech is punctuated take effect immediately.
- **"Restart Whisper Local" tray item.** Hotkey, model, and audio-device changes
  still need a restart to take effect; you can now do it from the tray in one
  click instead of hunting down the process. Relaunches the standalone `.exe`
  when running as one, otherwise re-execs the current interpreter.
- **Errors now flash where you're looking.** When a dictation produces no audio
  ("No audio — mic muted?") or no speech ("No speech detected"), the level
  overlay shows the reason for two seconds instead of silently vanishing — tray
  balloon notifications are often suppressed by Windows focus-assist, so the
  failure was easy to miss.
- **Two new checkboxes in the settings window's Post-process tab** for
  `inline_formatting_absorb_punctuation` (fixes doubled punctuation like
  "hello,, world") and `inline_formatting_extend`, with a pointer to the
  `inline_formatting_replacements` map in the settings file.

### Changed
- **First-launch console banner shows your actual hotkeys.** It previously
  hardcoded the Windows defaults (`Ctrl+Win`, etc.), which were wrong on macOS
  and after any customization; it now interpolates the configured record,
  rephrase, command, cancel, and pause keys.
- **Tray menu decluttered.** Removed the duplicate "Open settings file..." entry
  (it did the same thing as "Edit hotwords / settings..."), renamed the survivor
  to "Edit settings file...", and folded the six diagnostic actions into a
  "Help & diagnostics" submenu.
- **Honest Save dialog.** The settings-window save confirmation no longer implies
  every change is instant; it spells out that formatting applies on the next
  dictation while hotkey/model/audio changes need a restart.

## [0.14.1]

### Fixed (security sweep)
- **Reset to defaults no longer wipes your dictionary.** The `--settings` reset
  promised hotwords survive but deleted the file they live in; it now preserves
  `whisper.hotwords` across the reset.
- **Diagnostic bundle no longer leaks Ollama credentials.** A custom endpoint with
  `user:pass@` or `?token=` was masked in `user_settings.yaml` but printed verbatim
  in `doctor.txt` in the same public-issue zip; URL credentials and secret query
  params are now scrubbed from every bundled file.
- **`--serve` rejects negative `Content-Length`** (previously bypassed the upload cap).
- **Inline-formatting absorb mode** no longer glues words or eats paragraph/line
  breaks when used with the built-in English cue words.
- README now documents the standalone `.exe` install path + SmartScreen note;
  troubleshooting covers the unsigned-app warning and first-launch bootstrap wait.

## [0.14.0]

### Added
- **`inline_formatting_absorb_punctuation`** (opt-in) — when you speak cue words,
  Whisper inserts its own prosody punctuation around them ("hello comma world" →
  "Hello, comma, world."), which a literal swap left as artifacts ("Hello,, world.").
  With this on, each cue phrase also absorbs the runs of commas/periods/whitespace
  hugging it, and the replacement's own spacing wins (define e.g. `", "` / `" → "`).
  Pure-`re`, regex-escaped, word-boundary guarded — no ReDoS/injection. Fixes the
  polluted-output bug reported in Discussion #1 by @mz8i. Default off (no regression).

## [0.13.0]

### Added
- **Per-app formatting overrides** — app rules (`app_rules.yaml`) can now set
  `capitalize_first`, `ensure_punctuation`, `strip_trailing_period`, and
  `inline_formatting` per app, on top of the existing prompt/language/delivery
  controls. Adapt the writing style by context: verbatim in a code editor, full
  sentences in email. Ships with a sensible code-editor default.
- **Streaming commit-on-endpoint delivery (experimental, opt-in)** —
  `streaming.deliver_to_cursor: true` (requires `streaming_enabled`). Finalized
  phrases are typed to the cursor *as you speak* (Wispr-Flow style) and the final
  Whisper pass is skipped for that recording. Delivery runs on a dedicated worker
  thread so the audio callback never blocks. Only applies to plain dictation into
  a real text field with auto-paste on; command/rephrase modes and
  copy-only/suppressed apps are unaffected. Trade-off: the lighter streaming
  model's accuracy instead of the full Whisper transcription.

## [0.12.0]

### Added
- **Customizable inline voice formatting** (`postprocess.inline_formatting_replacements`)
  — define your own spoken-phrase → symbol map, essential for non-English dictation
  (e.g. Polish) where Whisper won't emit the built-in English triggers. Runs after
  Whisper and before any Ollama step; whole-word, case-insensitive, regex-safe. By
  default replaces the English defaults; `inline_formatting_extend: true` keeps them
  and appends yours. (Requested in Discussion #1 by @mz8i.)

## [0.11.0]

### Added
- **Start on login (autostart)** — opt-in, built in. New `autostart` module (Windows
  `HKCU\...\Run` via stdlib `winreg`; macOS LaunchAgent). Enable via the tray
  **Start on login** checkbox, the first-run welcome checkbox, or
  `whisper-local --enable-autostart` / `--disable-autostart`. Launches windowless
  (no console flash). Off until you choose it.

### Changed
- **Default Whisper model is now `base`** (was `tiny`) — noticeably more accurate out
  of the box and still real-time on CPU (~141 MB first download).
- **Default recording mode is now `push_to_talk`** (was `toggle`) — hold the hotkey to
  talk, release to transcribe. This matches the onboarding/setup-wizard guidance
  (previously the welcome screens said "hold" while the default was toggle).

## [0.10.0]

### Added
- **Local OpenAI-compatible API server** (`whisper-local --serve`) — exposes `POST /v1/audio/transcriptions` on `localhost:7777`. Drop-in for Cursor, Open WebUI, VS Code Continue, n8n, anything that speaks the OpenAI Whisper API. Fully offline.
- **`--selftest` command** — automated sanity check: audio capture, model load, end-to-end transcription, clipboard round-trip. Catches 90% of first-launch issues in one command.
- **`--cheat-sheet` command** — opens a window showing your **currently configured** hotkeys, including transform hotkeys. Reachable from the tray (**Hotkey cheat sheet...**).
- **`--bundle-logs` command** — creates a redacted zip of recent logs + `--doctor` output + crash dumps. Attach to bug reports. Reachable from the tray (**Bundle logs for bug report...**).
- **First-run welcome window** — appears once on first launch with 3 short tips (tray icon location, hotkey hint, troubleshooting commands). Privacy assurance baked in.
- **Audio device disconnect recovery** — if a USB mic is unplugged mid-recording, the app falls back to default input and resumes silently (up to 3 retries).
- **Silent-mic detection** — if the recording is essentially zero amplitude, the app warns the user (mic muted / unplugged / OS permission denied).
- **Settings UI search box** — filter settings across all tabs with live highlighting. Ctrl+F focuses search.
- **Settings UI Reset / Backup / Restore buttons** — one-click reset to defaults, plus Backup… and Restore… file pickers wired to `--export-settings` / `--import-settings`.
- **Settings UI** — 4-tab Tkinter window covering all common settings; no YAML editing required.
- **Transcript history window** (`--history`) — searchable browser of every past transcription with preview pane and click-to-copy.
- **Persistent transcript journal** — every successful delivery is appended to `transcripts.jsonl` (last 2000 entries, auto-rotates).
- **Noise suppression** (`audio.noise_suppression.enabled`) — opt-in spectral gating via `noisereduce`; install with `pip install 'whisper-local[noise]'`.
- **Opt-in update notifications** (`update_check.enabled`) — daily GitHub release check; no audio or transcript data is ever transmitted.
- **Release pipeline** (`.github/workflows/release.yml`) — tag-triggered CI: tests → build wheel → publish to PyPI → create GitHub Release with the wheel attached.
- **Community setup** — `CODE_OF_CONDUCT.md`, `SECURITY.md`, `AUTHORS.md`, `CITATION.cff`, issue/PR templates, Dependabot, `.editorconfig`.
- **Docs** — `docs/troubleshooting.md` and `docs/faq.md` for the most common questions and symptom→fix table.

### Changed
- Repositioned README for open-source / privacy-first audience; expanded SEO and comparison tables (Wispr Flow, Dragon, Otter, WSR).
- LICENSE credits both Pin Wang (upstream author) and Rohit Burani (fork maintainer).

## [0.9.0] - 2026-05-11 (drajb/whisper-local fork)

### Added
- **Floating level overlay** — Wispr Flow–style pill at the screen edge that vibrates with your voice, shows the live streaming transcript, morphs to "Transcribing…" during processing, and flashes green/red on success/failure. Configurable position (6 presets), click-through by default.
- **Notepad fallback** — if the foreground window is the desktop / Start Menu / no text field, the transcript opens in Notepad instead of disappearing.
- **Always-clipboard safety net** — every transcript is copied to the clipboard *before* any paste routing; you can always `Ctrl+V` anywhere as a recovery.
- **Dedicated rephrase hotkey** — `Ctrl+Shift+Win` selects, records instruction, sends to Ollama, pastes the rewrite back. No voice-command-mode detour.
- **Pause-all hotkey** — `Ctrl+Alt+Win` disables all Whisper Local hotkeys (except itself) until pressed again.
- **Smart Whisper prompt from selection** — opt-in `whisper.prompt_from_selection`: at recording start, the active selection seeds Whisper's `initial_prompt` for that recording.
- **Translation profile** — Whisper `task=translate`: speak any language, get English.
- **Continuous mode** — `audio.continuous_mode`: auto-restart recording after each delivery (Esc exits).
- **Auto-pause media** — `audio.pause_media_on_record`: sends system play/pause on recording start so Spotify/YouTube go quiet.
- **Voice command macros** — `then:` chain in `commands.yaml`, with a `delay: <seconds>` step for pacing.
- **Vocab import** — `whisper-local --import-vocab FOLDER` scans text files, ranks proper nouns / jargon by frequency, merges top 50 into `whisper.hotwords`.
- **Transcript export** — `whisper-local --export-transcripts FILE.{txt,md,csv}`.
- **Daily summary toast** — first launch of the day shows yesterday's word count and minutes saved.
- **Audit log** — opt-in `audit.enabled`: append-only `audit.log` of timestamp + event + app + char-count (no transcript text).
- **AI rephrase voice commands** — select text, say "make this concise" / "make this professional" / "fix grammar"; the selection is sent to local Ollama and the response replaces it.
- **Inline voice formatting** — say "comma", "period", "new line", "new paragraph", "question mark", "open quote", "dash" etc. mid-sentence to insert punctuation/structure.
- **Voice command DSL upgrade** — `match_regex:` patterns, `${selection}` / `${clipboard}` template vars, per-command `confirm:` flag.
- **Risky-shell confirmation** — voice commands matching dangerous patterns (`rm -r`, `format`, `shutdown`, redirects, `sudo`, etc.) now prompt before executing.
- **Setup wizard** — `whisper-local --setup` walks model selection (hardware-aware), recording mode, and microphone.
- **Stats dashboard** — `whisper-local --stats` and tray item show transcription history, words, minutes saved vs typing.
- **Multi-language quick-switch** — tray submenu of 15 languages, hot-swaps `whisper.language`.
- **Whisper warmup** — model runs a 1-second zeros transcription right after load so the first real recording skips JIT.
- **Auto-trim trailing silence** — VAD-style RMS scan trims the tail of each recording, removing Whisper's silence-induced hallucinations.
- **Tray mic level meter** — animated 6-bar level inside the tray icon's tooltip while recording.
- **Per-profile Whisper `initial_prompt`** — each profile primes Whisper for its context (code identifiers, chat tone, markdown notes).
- **Pre-roll audio buffer** — `sd.InputStream` is opened once at startup and runs continuously. A 500ms ring buffer is prepended to every recording, eliminating first-word clipping on push-to-talk launches. `latency='low'` for smaller PortAudio buffers.
- **Restart-on-second-launch** — launching while an instance is running now terminates the existing process via PID file + SIGTERM and takes over the lock instead of refusing to start.
- **`whisper-local --doctor`** — structured health check across runtime, dependencies, config, audio, model cache, hotkeys, and recent log errors.
- **Recent transcriptions menu** — last 10 transcriptions kept in a deque and exposed via `Recent` submenu in the system tray; click any to copy back to clipboard.
- **Hot-reload commands.yaml** — the file's mtime is checked before each match; edits take effect on the next transcription with no restart.
- **Tray notifications on failure** — empty transcription / no audio captured surface as a tray toast instead of silently dropping.
- **Crash reports** — uncaught exceptions write a timestamped report to `%APPDATA%\whisperkey\crashes\` with the traceback and last 50 log lines.
- **Log rotation** — `app.log` rotates at 5MB with 3 backups (was unbounded).
- **Smoke test suite** — `python -m unittest tests.test_smoke` covers package metadata, instance-manager wiring, hotkey utilities, asset path resolution, and YAML safety properties.
- **Personal launcher** — `whisper-local.cmd` plus Start Menu and Startup-folder shortcuts.

### Changed
- Rebrand from `whisper-key-local` → `whisper-local`. CLI: `whisper-local` / `wl`. Display name: "Whisper Local". Repo URL: `drajb/whisper-local`.
- Audio host matcher now does substring matching, so `audio.host: WASAPI` correctly resolves to "Windows WASAPI" instead of falling back to MME.
- Auto-updater removed entirely (network call + pip install path).
- Risky `reg add` voice commands removed from defaults.
- GitHub Actions workflows for Claude review removed (no longer wired to a secret).

### Fixed
- Defensive `os.path.isdir` checks around DLL search dirs in `platform/windows/gpu.py` (skips non-existent entries from `PATH`).

---

## [0.8.1] - 2026-04-18

### Added
- **Push-to-talk mode** - New `hotkey.recording_mode` config: hold the recording hotkey to record, release to stop and transcribe (#45)
- **Console window management** - Two exe variants:
  - `whisper-key.exe` - runs in Windows Terminal with full color (same as before)
  - `whisper-key-hideable.exe` - conhost with hide-to-tray support (`console.start_hidden` config option) (#50)

### Fixed
- Stop key requiring two presses in toggle mode (#54)

## [0.8.0] - 2026-03-17

### Added
- **GPU onboarding** - Detects your GPU on first launch and offers one-press install of CUDA or ROCm runtime libraries. Supports NVIDIA, AMD RDNA 2+, and RDNA 1 (manual setup) (#44)
- **Auto-update** - Checks PyPI for new versions on startup with option to update in-place (#43)
- **GPU and runtime detection** - Shows GPU model and runtime status on startup (#41)
- **Overlay config** - Config updates now merge cleanly without overwriting user comments or structure (#40)
- `initial_prompt` config option to bias Whisper transcription toward expected content (#39)
- `log_transcriptions` config option (default: off) for privacy

### Changed
- **Replaced PyInstaller with pyapp** - Windows exe is now a single `whisper-key.exe` that bootstraps its own Python environment. No more zip extraction or separate AMD variant (#42)
- Updated README for new install flow

### Removed
- PyInstaller build system and related runtime hooks

## [0.7.1] - 2026-03-08

### Added
- **Transcription complete sound** - Optional audio notification when transcription finishes (`audio_feedback.transcription_complete_enabled`) (#35)
- **Custom hotwords** - Bias transcription toward specific words/phrases via `whisper.hotwords` config (#34)
- **Open model cache** shortcut in system tray menu
- CONTRIBUTING.md with PR guidelines

### Fixed
- **Portable exe crash on startup** - `commands.defaults.yaml` was not bundled in PyInstaller build, causing `[WinError 2]` crash when voice commands initialize (#37)
- Startup error handler now logs full traceback for better crash diagnostics

## [0.7.0] - 2026-02-27

### Added
- **Voice command mode** - Dedicated hotkey (`Alt+Win` / `Fn+Command`) records speech and matches against user-defined trigger phrases in `commands.yaml` (#33)
  - `run` action — execute shell commands (e.g., "open notepad" → `notepad.exe`)
  - `hotkey` action — send keyboard shortcuts (e.g., "undo" → `Ctrl+Z`)
  - `type` action — deliver pre-written text (e.g., "my email" → `user@example.com`)
  - Case-insensitive substring matching with longest-trigger-first priority
  - Auto-send support — press `Alt` to stop and send ENTER after type commands
- **Commands file shortcuts** in system tray menu for quick editing
- Terminal tab title set to "Whisper Key" on startup

### Changed
- **Hotkey config refactored** — replaced `stop_with_modifier` toggle with explicit `stop_key` and `auto_send_key` settings
- Recording hotkey is now start-only (no longer toggles)
- Cleaner console messages: one-line-per-hotkey format, indented recording output
- Renamed `documentation/` folder to `docs/`
- macOS config path moved to `~/.whisperkey`
- Updated GPU setup guide: simplified ROCm instructions, updated wheel versions

### Fixed
- ROCm runtime hook now finds pip-installed HIP SDK

## [0.6.3] - 2026-02-17

### Added
- **Direct text injection** - New `type` delivery method using native ctypes `SendInput` with `KEYEVENTF_UNICODE`, bypassing clipboard entirely (Windows only) (#21)
- **Configurable delivery method** - Choose between `paste` (clipboard + Ctrl+V) and `type` (direct key injection) via `clipboard.delivery_method`
- **Pre-paste delay** - `paste_pre_paste_delay` setting (50ms default) fixes intermittent empty paste caused by Windows Clipboard History service contention (#21)
- **Scaling auto-enter delay** - Type mode delay before Enter now scales with text length: `type_auto_enter_delay + chars/100 * type_auto_enter_delay_per_100_chars`
- **Real-time speech preview** - Experimental streaming transcription using sherpa-onnx (enable with `streaming.streaming_enabled: true`; downloads a small ~20MB model on first use)
- **Application icon** - PyInstaller exe now has a proper app icon
- **`wk` CLI alias** - Short command alias for `whisper-key`

### Fixed
- **Auto-paste empty text bug** - Clipboard race condition where Windows Clipboard History service contests clipboard between copy and paste, causing target app to receive nothing (#21)

### Changed
- Replaced pyautogui with native ctypes `SendInput` for keyboard simulation on Windows (smaller dependency footprint, atomic key injection)
- Restructured clipboard config: `paste_*` prefix for paste-mode settings, `type_*` for type-mode settings, `macos_*` for macOS-only
- Delivery method validation moved into platform keyboard modules
- Default `paste_clipboard_restore_delay` set to 0.5s

### Removed
- **pyautogui** dependency — replaced by native ctypes

## [0.6.2] - 2026-02-09

### Added
- **AMD GPU portable exe** - Separate ROCm build variant for AMD RX 5000+ GPUs
- **CPU/GPU mode display** - Shows device mode and compute type on startup
- **Distil-whisper models** - Added distil-medium.en and distil-small.en to default config

### Fixed
- **Model load crash** - Bundled correct MSVCP140.dll instead of PyInstaller's incompatible version (#22)
- **Tray icon path** - Fixed icon resolution for PyInstaller builds using `resolve_asset_path()`

### Changed
- Updated GPU setup guide with pip, pipx, and portable exe instructions for AMD GPUs
- Updated README with AMD GPU download variant

## [0.6.1] - 2026-02-04

### Added
- **macOS support** - Full platform abstraction layer with native integration for hotkeys (NSEvent), keyboard simulation (Quartz CGEvent), and system tray (#23)
  - Fn key modifier support for hotkeys
  - Accessibility permission prompt for auto-paste
  - Platform-specific default hotkeys: fn+ctrl (record), shift (cancel), cmd+v (paste)
- `--test` flag for running a separate test instance alongside the main app
- CUDA setup instructions in config file comments (cuDNN no longer required)

### Changed
- Reduced console verbosity by removing config update messages
- ten-vad is now a standard PyPI dependency (no separate install step needed)
- Updated README with macOS installation and usage instructions

### Fixed
- UTF-8 stdout encoding for special characters on Windows
- Audio feedback sounds going silent after idle periods on Windows (switched to winmm backend)
- PyPI package missing platform-specific tray icons
- PyInstaller build: ten_vad path and Windows platform assets

### Dependencies
- **ten-vad**: Now `>=1.0.6` (was git-only)
- **pyobjc-framework-Quartz**: Added for macOS (keyboard simulation)
- **pyobjc-framework-ApplicationServices**: Added for macOS (Accessibility permissions)

## [0.5.3] - 2026-01-19

### Fixed
- PyInstaller crash with ctranslate2 4.6.3 due to bundled MSVCP140.dll version mismatch

### Changed
- Replaced scipy with soxr for audio resampling (smaller bundle size)

### Dependencies
- **scipy**: Removed - no longer required
- **soxr**: Added `>=0.5.0` for high-quality audio resampling

## [0.5.2] - 2026-01-16

### Fixed
- Single-key hotkeys (e.g., F13) causing "hotkey already registered" error when `stop_with_modifier_enabled` was true (#14)

## [0.5.1] - 2026-01-16

### Fixed
- User settings file was showing "DO NOT EDIT THIS FILE" header from the defaults template

### Added
- Configurable paste hotkey setting (`clipboard.paste_hotkey`) - workaround for Claude Code changing CTRL+V to CTRL+SHIFT+V (possibly a bug)
- Console messages when opening log file and settings from system tray

## [0.5.0] - 2026-01-15

### Added
- **Custom local model support** - Load any Whisper model from a local folder or HuggingFace path (#10)
- **New models**: large-v3-turbo and distil-large-v3.5
- **View Log** shortcut in system tray menu (#9)
- **Advanced Settings** shortcut in system tray menu

### Changed
- Config key renamed from `whisper.model_size` to `whisper.model`
- Model menu in system tray now built dynamically with grouped separators
- Updated model download sizes to reflect actual faster-whisper downloads

### Fixed
- Cache detection for non-Systran models (e.g., large-v3-turbo showed "Downloading..." when already cached)
- Config section headers duplicating on save

### Dependencies
- **faster-whisper**: `>=1.1.1` → `>=1.2.1`
  Required for distil-large-v3.5 support
- **ctranslate2**: Added explicit `>=4.6.3` requirement
  May fix GPU crashes on systems without cuDNN installed (#15)

## [0.4.0] - 2026-01-14

### Added
- Audio source selection from system tray menu (WASAPI devices)
- WASAPI loopback support with bundled custom PortAudio DLL for recording system audio
- Version display in startup message

### Fixed
- WASAPI devices that don't support 16kHz now work via automatic resampling
- WASAPI stream reopen race condition with OS-level cleanup delay
- User feedback when audio device switch fails

## [0.3.0] - 2025-08-19

### Added
- Complete PyPI package distribution support with robust asset resolution
- Audio recording duration display
- Cancel recording hotkey with distinct sound feedback

### Changed
- Unified version tracking from pyproject.toml
- Centralized user data directory with proper app.log location handling
- Enhanced release script to include git push and use version-specific changelog notes
- Updated README with new install instructions

### Fixed
- Various typos and documentation inconsistencies

## [0.2.0] - 2025-08-15

### Added
- Max recording duration with callback-based duration limiting for audio capture
- Intelligent hotkey conflict detection with automatic resolution
- Global exception handling with stderr redirection to app.log
- VAD configuration reorganization into dedicated Voice Activity Detection section
- Instance Manager component (renamed from single_instance.py for consistency)

### Changed
- Massive code reduction: 50% reduction across 11 core files (4,200 → 2,087 lines)
- Complete removal of redundant docstrings and beginner-friendly comments
- Simplified component interfaces and eliminated circular dependencies
- Enhanced build script with improved Start Menu compatibility and asset path resolution
- Updated automation workflow to focus on real issues over defensive programming
- Exception handling standardization across all components
- Import reorganization following PEP 8 standards
- Magic number extraction to named constants
- Component interface simplification with better separation of concerns

### Fixed
- Critical race conditions in transcription pipeline and pending model changes
- Bare except clause that could mask critical exceptions
- Inconsistent OptionalComponent usage in SystemTray type annotations

### Removed
- Entire test suite to focus on shipping over ceremony
- Defensive programming patterns and unnecessary validation
- Windows API clipboard fallback complexity
- Complex model loading progress tracking
- Redundant configuration options and unused settings
- Dead code and unused functions throughout codebase

## [0.1.3] - 2025-08-11

### Added
- Comprehensive CHANGELOG.md for project releases
- Version bump command for Claude AI assistant

### Changed
- Updated build instructions and removed redundant builder.py

### Fixed
- Single instance detector exit error in built executable

## [0.1.2] - 2025-08-11

### Added
- Single-instance detection with mutex to prevent multiple app instances
- TEN VAD (Voice Activity Detection) pre-check system with advanced post-processing
- Audio feedback component for recording events
- PyInstaller packaging system for Windows executable distribution
- Auto-enter hotkey functionality with configurable modifiers
- Stop-with-modifier hotkey functionality
- Alternative keycode checker tool for hotkey configuration
- Context manager for consistent error handling across components

### Changed
- Default Whisper model changed from `tiny` to `base` for better accuracy
- Default hotkeys updated to CTRL+WIN+SPACE (record) and CTRL+WIN+SHIFT+SPACE (stop)
- Renamed `auto_enter_delay` to `key_simulation_delay` for clarity
- Simplified clipboard copy operation for better performance
- Default console logging level set to warning for regular users
- Disabled UPX compression in PyInstaller to reduce antivirus false positives
- Improved system tray model selection to show actual model names
- Streamlined user feedback messages around clipboard actions and startup

### Fixed
- CTRL+C unresponsiveness by adding proper hotkey listener cleanup during shutdown
- Windows key support in hotkey detection
- Auto-enter hotkey now respects auto-paste setting
- Config validation now persists properly to user settings file
- YAML structure corruption by using clean config template
- Unicode logging errors on Windows
- Executable Start Menu launch bug with working directory
- Module imports after directory refactor

### Removed
- `suppress_warnings` config option and related code
- Redundant system tray print statements
- Duplicate "Ready to paste" message

## [0.1.1] - 2025-07-15

### Added
- Complete working whisper speech-to-text application
- Comprehensive configuration system with YAML support
- Interactive key helper utility for hotkey configuration
- Auto-paste feature with Windows API integration
- System tray icon functionality with visual recording status
- User settings system with system tray controls
- Clipboard preservation feature
- Model selection submenu in system tray
- English-specific model options
- Async model loading with responsive system tray
- Tool to clear application log file
- Tool to clear model cache

### Changed
- Refactored project structure and updated documentation
- Renamed main.py to whisper-key.py for better clarity
- Renamed log file from whisper_app.log to app.log
- Updated to use faster-whisper framework
- Improved model download messaging with cache detection

### Fixed
- Module imports and directory structure issues
- System tray menu organization and cleanup

## [0.1.0] - 2025-06-01

### Added
- Initial project setup
- Core speech-to-text functionality
- Basic hotkey detection
- Audio recording capabilities
- Clipboard integration