# selftest.py
# Automated end-to-end diagnostic invoked by `whisper-local --selftest`.
# Runs four independent checks (mic capture, model load, transcription, clipboard)
# and prints each result with a specific fix hint on failure. Returns 0 if every
# check passes, 1 otherwise — so it can be wired into CI or first-run flows.

import logging
import sys
import time

logger = logging.getLogger(__name__)


# Public entry point — called from main.py when --selftest is passed.
# Prints a banner, runs each stage in order, and aggregates failures into
# a single summary so the user sees everything at once instead of having
# to re-run after each fix.
def run_selftest() -> int:
    print("\n🔬 Whisper Local — self-test\n" + "─" * 50)
    failures = []

    print("\n[1/4] Audio capture")
    ok, msg = _test_audio_capture()
    _report(ok, msg, failures, "audio-capture")

    print("\n[2/4] Whisper model loadable")
    ok, msg = _test_model_loadable()
    _report(ok, msg, failures, "model-load")

    print("\n[3/4] End-to-end transcription (2-second silence)")
    ok, msg = _test_end_to_end()
    _report(ok, msg, failures, "transcribe")

    print("\n[4/4] Clipboard read/write")
    ok, msg = _test_clipboard()
    _report(ok, msg, failures, "clipboard")

    print("\n" + "─" * 50)
    if not failures:
        print("✅ All checks passed. You're ready to dictate.\n")
        return 0

    print(f"❌ {len(failures)} check(s) failed:\n")
    for name, reason, fix in failures:
        print(f"  • {name}: {reason}")
        if fix:
            print(f"    → fix: {fix}")
    print()
    return 1


# Shared printer used by each stage. On success, msg is a string; on failure,
# msg is a (reason, fix_hint) tuple so the user always sees an actionable next step.
def _report(ok, msg, failures, name):
    if ok:
        print(f"    ✓ {msg}")
    else:
        reason, fix = msg
        print(f"    ✗ {reason}")
        failures.append((name, reason, fix))


# Stage 1: verify the configured mic can capture audio at its native sample rate
# (resampling to 16 kHz afterward if needed). RMS check catches muted mics and
# OS privacy denials where sounddevice reads zeros without throwing.
def _test_audio_capture():
    try:
        import numpy as np
        import sounddevice as sd
    except ImportError as e:
        return False, (f"Missing audio library: {e}", "pip install --upgrade whisper-local")

    device_index = None
    configured_host = None
    try:
        from .config_manager import ConfigManager
        audio_cfg = ConfigManager(quiet=True).get_audio_config()
        configured_host = audio_cfg.get('host')
        input_device = audio_cfg.get('input_device', 'default')
        if isinstance(input_device, int) and input_device >= 0:
            device_index = input_device
        elif isinstance(input_device, str) and input_device.isdigit():
            device_index = int(input_device)
        elif configured_host:
            from .doctor import _resolve_host_default_input
            device_index = _resolve_host_default_input(configured_host)
    except Exception:
        pass

    try:
        device_info = sd.query_devices(device_index) if device_index is not None else sd.query_devices(kind='input')
    except Exception as e:
        return False, (f"No usable input device: {e}",
                       "Check your mic is plugged in and selected in OS settings")

    native_rate = int(device_info.get('default_samplerate') or 16000)
    if native_rate <= 0:
        native_rate = 16000

    try:
        frames = max(1, int(0.5 * native_rate))
        recording = sd.rec(frames, samplerate=native_rate, channels=1, dtype='float32', device=device_index)
        sd.wait()
        from .safe_io import downmix_to_mono
        mono = downmix_to_mono(recording).astype(np.float32)
        if native_rate != 16000:
            try:
                import soxr
                mono = soxr.resample(mono, native_rate, 16000).astype(np.float32)
            except Exception:
                pass
        rms = float(np.sqrt(np.mean(mono ** 2)))
        if rms < 1e-6:
            return False, ("Mic captured pure silence: could be muted or permission denied",
                           "Windows: Settings -> Privacy -> Microphone, allow desktop apps. "
                           "macOS: System Settings -> Privacy -> Microphone, allow Terminal/your shell.")
        rate_note = f" at {native_rate} Hz" if native_rate != 16000 else ""
        return True, f"Captured {len(recording)} samples{rate_note} (RMS={rms:.4f})"
    except Exception as e:
        return False, (f"Recording failed: {e}", "Check mic permissions and that no other app is holding the device")


# Stage 2: verify the configured Whisper model is resolvable without actually
# loading it (model load itself happens in stage 3). Catches typos, deleted
# custom models, and the whisper_cpp-without-pywhispercpp case.
def _test_model_loadable():
    try:
        from .config_manager import ConfigManager
        from .model_registry import ModelRegistry
        cm = ConfigManager(quiet=True)
        whisper_cfg = cm.get_whisper_config()
        model_key = whisper_cfg.get('model', 'tiny')

        backend = whisper_cfg.get('backend', 'faster_whisper')
        if backend == 'whisper_cpp':
            try:
                import pywhispercpp  # noqa: F401
            except ImportError:
                return False, ("whisper_cpp backend selected but pywhispercpp not installed",
                               "pip install pywhispercpp")

        registry = ModelRegistry(
            whisper_models_config=whisper_cfg.get('models', {}),
            streaming_models_config={}
        )
        model_info = registry.get_model(model_key)
        if not model_info:
            return False, (f"Configured model '{model_key}' not in registry", "")
        return True, f"Backend={backend}  model={model_key}  -> {model_info.source}"
    except Exception as e:
        return False, (f"Model registry load failed: {e}", "Check user_settings.yaml")


class _ErrorCaptureHandler(logging.Handler):
    def __init__(self):
        super().__init__(level=logging.ERROR)
        self.messages = []

    def emit(self, record):
        self.messages.append(record.getMessage())


# Stage 3: load the model and transcribe 2 seconds of silence. Because
# WhisperEngine swallows exceptions and returns None (which it also returns for
# legitimately empty silence transcripts), attach a scoped ERROR handler and
# check model state so real load/CUDA/decode crashes never pass silently.
def _test_end_to_end():
    error_handler = _ErrorCaptureHandler()
    engine_logger = logging.getLogger("whisper_key.whisper_engine")
    cpp_logger = logging.getLogger("whisper_key.whisper_engine_cpp")
    engine_logger.addHandler(error_handler)
    cpp_logger.addHandler(error_handler)
    try:
        import numpy as np
        from .config_manager import ConfigManager
        from .model_registry import ModelRegistry
        from .voice_activity_detection import VadManager

        cm = ConfigManager(quiet=True)
        whisper_cfg = cm.get_whisper_config()
        vad_cfg = cm.get_vad_config()

        registry = ModelRegistry(
            whisper_models_config=whisper_cfg.get('models', {}),
            streaming_models_config={}
        )
        vad_manager = VadManager(
            vad_precheck_enabled=False,
            vad_realtime_enabled=False,
            vad_onset_threshold=vad_cfg.get('vad_onset_threshold', 0.5),
            vad_offset_threshold=vad_cfg.get('vad_offset_threshold', 0.5),
            vad_min_speech_duration=vad_cfg.get('vad_min_speech_duration', 0.1),
            vad_silence_timeout_seconds=999.0,
        )

        from .whisper_engine import WhisperEngine
        backend = whisper_cfg.get('backend', 'faster_whisper')
        if backend == 'whisper_cpp':
            from .whisper_engine_cpp import WhisperEngineCpp
            engine = WhisperEngineCpp(
                model_key=whisper_cfg['model'], device=whisper_cfg['device'],
                compute_type=whisper_cfg['compute_type'], language='en',
                beam_size=1, initial_prompt='', hotwords=[], task='transcribe',
                vad_manager=vad_manager, model_registry=registry,
            )
        else:
            engine = WhisperEngine(
                model_key=whisper_cfg['model'], device=whisper_cfg['device'],
                compute_type=whisper_cfg['compute_type'], language='en',
                beam_size=1, initial_prompt='', hotwords=[], task='transcribe',
                vad_manager=vad_manager, model_registry=registry,
            )

        if getattr(engine, 'model', None) is None:
            return False, ("Whisper model failed to load",
                           "Run --doctor for more detail. Try `whisper-local --setup` if model never loaded.")

        t0 = time.time()
        silence = np.zeros(2 * 16000, dtype=np.float32)
        result = engine.transcribe_audio(silence)
        if error_handler.messages:
            return False, (f"Transcription failed: {error_handler.messages[0]}",
                           "Run --doctor for more detail. Try `whisper-local --setup` if model never loaded.")
        elapsed = time.time() - t0
        status = f"{len(result)} chars" if result else "empty as expected for silence"
        return True, f"Transcribed 2s of silence in {elapsed:.2f}s ({status}; model warmup included)"
    except Exception as e:
        return False, (f"Transcription failed: {e}",
                       "Run --doctor for more detail. Try `whisper-local --setup` if model never loaded.")
    finally:
        engine_logger.removeHandler(error_handler)
        cpp_logger.removeHandler(error_handler)


# Returns True when the OS clipboard currently holds non-text data (such as an
# image) so the round-trip test skips instead of wiping it.
def _clipboard_has_non_text() -> bool:
    import os
    import shutil
    import subprocess

    if os.environ.get('WAYLAND_DISPLAY') and shutil.which('wl-paste'):
        try:
            proc = subprocess.run(['wl-paste', '--list-types'], capture_output=True, text=True, timeout=2.0)
            if proc.returncode == 0:
                types = {line.strip() for line in proc.stdout.splitlines() if line.strip()}
                if types and not (types & {'text/plain', 'text/plain;charset=utf-8', 'UTF8_STRING', 'STRING'}):
                    return True
        except Exception:
            pass
    elif os.environ.get('DISPLAY') and shutil.which('xclip'):
        try:
            proc = subprocess.run(
                ['xclip', '-o', '-selection', 'clipboard', '-t', 'TARGETS'],
                capture_output=True, text=True, timeout=2.0,
            )
            if proc.returncode == 0:
                targets = {line.strip() for line in proc.stdout.splitlines() if line.strip()}
                meaningful = {t for t in targets if t not in {'TARGETS', 'TIMESTAMP', 'MULTIPLE'}}
                if meaningful and not (meaningful & {'UTF8_STRING', 'STRING', 'TEXT', 'text/plain', 'text/plain;charset=utf-8'}):
                    return True
        except Exception:
            pass
    elif sys.platform == 'win32':
        try:
            import win32clipboard
            win32clipboard.OpenClipboard()
            try:
                has_text = win32clipboard.IsClipboardFormatAvailable(win32clipboard.CF_UNICODETEXT)
                has_any = win32clipboard.EnumClipboardFormats(0) != 0
                if has_any and not has_text:
                    return True
            finally:
                win32clipboard.CloseClipboard()
        except Exception:
            pass
    return False


# Stage 4: verify clipboard round-trip. Skips if the clipboard currently holds
# non-text data (so images/files are never wiped) and restores text afterward.
def _test_clipboard():
    try:
        import pyperclip
    except ImportError:
        return False, ("pyperclip not installed", "pip install --upgrade whisper-local")
    if _clipboard_has_non_text():
        return True, "Skipped (clipboard holds non-text data; left untouched)"
    try:
        prev = pyperclip.paste()
        marker = f"__whisper-local-selftest-{int(time.time())}"
        pyperclip.copy(marker)
        time.sleep(0.05)
        got = pyperclip.paste()
        try:
            pyperclip.copy(prev)
        except Exception:
            pass
        if got != marker:
            return False, ("Clipboard write didn't round-trip",
                           "Another clipboard manager may be interfering")
        return True, "Clipboard round-trip OK"
    except Exception as e:
        return False, (f"Clipboard error: {e}",
                       "Check no clipboard manager is blocking access")


if __name__ == "__main__":
    sys.exit(run_selftest())
