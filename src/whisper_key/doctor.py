# doctor.py
# `whisper-local --doctor` health check. Walks runtime, dependencies, config,
# audio devices, GPU/precision, Whisper model cache, hotkeys, post-process/Ollama,
# transforms, and recent log errors, printing a per-section report.
# Exit 0 = clean, 1 = issues.

import http.client
import importlib
import os
import platform
import sys
from pathlib import Path

GREEN = "\033[32m"
RED = "\033[31m"
YELLOW = "\033[33m"
DIM = "\033[2m"
BOLD = "\033[1m"
RESET = "\033[0m"

OK = f"{GREEN}[OK]{RESET}  "
WARN = f"{YELLOW}[!]{RESET}   "
FAIL = f"{RED}[X]{RESET}   "
INFO = f"{DIM}[i]{RESET}   "

PLAIN_OK = "[OK]  "
PLAIN_WARN = "[!]   "
PLAIN_FAIL = "[X]   "
PLAIN_INFO = "[i]   "

REQUIRED_PACKAGES = [
    "faster_whisper", "ctranslate2", "numpy", "soxr", "sounddevice",
    "pyperclip", "ruamel.yaml", "pystray", "PIL", "playsound3", "ten_vad",
]


# Scoped output sink so bundle_logs can capture doctor output into a StringIO
# without hijacking global sys.stdout on a background thread.
class _DoctorOutput:
    def __init__(self, stream=None):
        self.stream = stream if stream is not None else sys.stdout
        isatty = getattr(self.stream, "isatty", None)
        self.use_color = bool(isatty and isatty() and "NO_COLOR" not in os.environ)

    def write(self, text=""):
        self.stream.write(f"{text}\n")

    def bold(self, text: str) -> str:
        return f"{BOLD}{text}{RESET}" if self.use_color else text

    def dim(self, text: str) -> str:
        return f"{DIM}{text}{RESET}" if self.use_color else text

    def status_label(self, level: str) -> str:
        if self.use_color:
            return {"ok": OK, "warn": WARN, "fail": FAIL, "info": INFO}[level]
        return {"ok": PLAIN_OK, "warn": PLAIN_WARN, "fail": PLAIN_FAIL, "info": PLAIN_INFO}[level]


class Check:
    def __init__(self, name):
        self.name = name
        self.status = None
        self.level = "info"
        self.detail = ""

    def ok(self, detail=""):
        self.level = "ok"
        self.status = OK
        self.detail = detail
        return self

    def warn(self, detail=""):
        self.level = "warn"
        self.status = WARN
        self.detail = detail
        return self

    def fail(self, detail=""):
        self.level = "fail"
        self.status = FAIL
        self.detail = detail
        return self

    def info(self, detail=""):
        self.level = "info"
        self.status = INFO
        self.detail = detail
        return self

    def print(self, out: _DoctorOutput = None):
        target = out if out is not None else _DoctorOutput()
        line = f"{target.status_label(self.level)}{self.name}"
        if self.detail:
            line += f"  {target.dim(self.detail)}"
        target.write(line)


# Runs all health checks and writes to `stream` (defaults to stdout).
# Pass probe_live_apis=False when bundling logs to avoid billed API calls.
def run_doctor(stream=None, probe_live_apis: bool = True) -> int:
    out = _DoctorOutput(stream)
    heading = out.bold("Whisper Local - Doctor")
    out.write(f"\n{heading}\n{'=' * 24}\n")

    failures = 0
    failures += _section_runtime(out)
    failures += _section_packages(out)
    failures += _section_config(out)
    failures += _section_audio(out)
    failures += _section_gpu(out)
    failures += _section_model(out)
    failures += _section_hotkeys(out)
    failures += _section_postprocess_and_rules(out, probe_live_apis=probe_live_apis)
    failures += _section_logs(out)

    out.write()
    if failures == 0:
        msg = "All checks passed."
        out.write(f"{GREEN}{BOLD}{msg}{RESET}\n" if out.use_color else f"{msg}\n")
        return 0
    summary = f"{failures} issue(s) found."
    if out.use_color:
        out.write(f"{RED}{BOLD}{summary}{RESET}  Review the [X] lines above.\n")
    else:
        out.write(f"{summary}  Review the [X] lines above.\n")
    return 1


def _section_runtime(out: _DoctorOutput) -> int:
    out.write(out.bold("Runtime"))
    failures = 0

    py_version = f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}"
    if sys.version_info >= (3, 11):
        Check("Python version").ok(py_version).print(out)
    else:
        Check("Python version").fail(f"{py_version} (need >=3.11)").print(out)
        failures += 1

    Check("Platform").info(f"{platform.system()} {platform.release()}").print(out)

    # Too-old msvcp140.dll = silent hard crash at model load (see platform/windows/app.py)
    if sys.platform == "win32":
        try:
            from .platform import app as platform_app
            detail, warning = platform_app.native_runtime_status()
            if warning:
                Check("VC++ runtime").fail(warning).print(out)
                failures += 1
            else:
                Check("VC++ runtime").ok(detail).print(out)
        except Exception as e:
            Check("VC++ runtime").fail(str(e)).print(out)
            failures += 1

    try:
        from .utils import get_version
        Check("Whisper Local version").ok(get_version()).print(out)
    except Exception as e:
        Check("Whisper Local version").fail(str(e)).print(out)
        failures += 1

    out.write()
    return failures


def _section_packages(out: _DoctorOutput) -> int:
    out.write(out.bold("Dependencies"))
    failures = 0

    for pkg in REQUIRED_PACKAGES:
        try:
            importlib.import_module(pkg)
            Check(pkg).ok().print(out)
        except ImportError as e:
            Check(pkg).fail(str(e)).print(out)
            failures += 1

    if sys.platform == "win32":
        for pkg in ("win32api", "global_hotkeys"):
            try:
                importlib.import_module(pkg)
                Check(pkg).ok().print(out)
            except ImportError as e:
                Check(pkg).fail(str(e)).print(out)
                failures += 1

    out.write()
    return failures


def _section_config(out: _DoctorOutput) -> int:
    out.write(out.bold("Configuration"))
    failures = 0

    try:
        from .utils import get_user_app_data_path
        config_dir = Path(get_user_app_data_path())
        Check("Config directory").ok(str(config_dir)).print(out)

        if not os.access(config_dir, os.W_OK):
            Check("Config directory writable").fail("not writable").print(out)
            failures += 1
        else:
            Check("Config directory writable").ok().print(out)
    except Exception as e:
        Check("Config directory").fail(str(e)).print(out)
        return failures + 1

    user_settings = config_dir / "user_settings.yaml"
    failures += _check_yaml_parses("user_settings.yaml", user_settings, required=False, out=out)

    commands_yaml = config_dir / "commands.yaml"
    failures += _check_yaml_parses("commands.yaml", commands_yaml, required=False, count_key="commands", out=out)

    try:
        from .config_manager import ConfigManager
        cfg = ConfigManager(quiet=True)
        Check("Effective config loads").ok().print(out)
        whisper_cfg = cfg.get_whisper_config()
        Check("Selected model").info(
            f"{whisper_cfg.get('model', '?')} on {whisper_cfg.get('device', '?')} "
            f"({whisper_cfg.get('compute_type', '?')})").print(out)
        hotkey_cfg = cfg.get_hotkey_config()
        Check("Recording mode").info(hotkey_cfg.get('recording_mode', 'toggle')).print(out)
        Check("Recording hotkey").info(hotkey_cfg.get('recording_hotkey', '?')).print(out)
    except Exception as e:
        Check("Effective config loads").fail(str(e)).print(out)
        failures += 1

    out.write()
    return failures


def _check_yaml_parses(label: str, path: Path, required: bool, count_key: str = None, out: _DoctorOutput = None) -> int:
    if not path.exists():
        if required:
            Check(label).fail(f"missing at {path}").print(out)
            return 1
        Check(label).info("not present (defaults will be used)").print(out)
        return 0
    try:
        from ruamel.yaml import YAML
        with open(path, encoding="utf-8") as f:
            data = YAML().load(f)
        detail = ""
        if count_key and isinstance(data, dict) and isinstance(data.get(count_key), list):
            detail = f"{len(data[count_key])} entries"
        Check(label).ok(detail).print(out)
        return 0
    except Exception as e:
        Check(label).fail(str(e)).print(out)
        return 1


def _section_audio(out: _DoctorOutput) -> int:
    out.write(out.bold("Audio"))
    failures = 0

    try:
        import sounddevice as sd
        from .config_manager import ConfigManager
        cfg = ConfigManager(quiet=True).get_audio_config()
        configured_host = cfg.get('host')

        # sd.query_devices(kind='input') returns the OS default, which on Windows is
        # the MME copy of the mic. The app opens the configured host's default
        # instead, so probing the OS default reports the wrong device and the wrong
        # sample rate. Resolve the same way the app does.
        os_default = None
        os_host = "unknown"
        try:
            os_default = sd.query_devices(kind='input')
            os_host = sd.query_hostapis(os_default['hostapi'])['name']
        except Exception:
            pass

        device_index = _resolve_host_default_input(configured_host) if configured_host else None
        if device_index is None:
            if os_default is None:
                raise RuntimeError("No input audio device found")
            in_use = os_default
            Check("Default input device").ok(f"{in_use.get('name', '?')}  (OS default)").print(out)
            Check("Host API").info(f"{os_host}  (auto-selected)").print(out)
        else:
            in_use = sd.query_devices(device_index)
            Check("Default input device").ok(
                f"{in_use.get('name', '?')}  (device {device_index})").print(out)
            Check("Host API (configured)").info(
                f"{configured_host}  (OS default host: {os_host})").print(out)
        sample_rate = in_use.get('default_samplerate') or 0
        Check("Sample rate").info(f"{int(sample_rate)} Hz").print(out)

        # Windows endpoint DSP is tuned for call intelligibility, not for speech
        # recognition, and it sits upstream of anything this app can change.
        detail, affects_in_use = _windows_mic_enhancements_note(in_use.get('name', ''))
        if detail:
            check = Check("Mic enhancements")
            (check.warn(detail) if affects_in_use else check.info(detail)).print(out)
    except Exception as e:
        Check("Audio device probe").fail(str(e)).print(out)
        failures += 1

    out.write()
    return failures


# Mirrors StateManager._get_default_device_for_host. The app opens the configured
# host API's default input, so that is the device --doctor must report on.
def _resolve_host_default_input(host_name: str):
    try:
        import sounddevice as sd

        target_index = None
        target_host = None
        for idx, host in enumerate(sd.query_hostapis()):
            # Substring match: config.defaults.yaml documents bare "WASAPI" as legal,
            # while the host reports itself as "Windows WASAPI".
            if host_name.lower() in host['name'].lower() or host['name'].lower() in host_name.lower():
                target_index = idx
                target_host = host
                break
        if target_host is None:
            return None

        default_input = target_host.get('default_input_device', -1)
        if default_input is not None and default_input >= 0:
            if sd.query_devices(default_input).get('max_input_channels', 0) > 0:
                return default_input

        for idx, device in enumerate(sd.query_devices()):
            if device['hostapi'] == target_index and device.get('max_input_channels', 0) > 0:
                return idx
    except Exception:
        return None
    return None


# Windows endpoint DSP ("Audio enhancements") sits between the microphone and the
# app. Vendor voice-comms chains are tuned for call intelligibility, not for ASR,
# and can suppress exactly the low-energy speech Whisper needs.
#
# The toggle writes PKEY_AudioEndpoint_Disable_SysFx = 1. Two traps, both of which
# produced a false "enhancements are on" here before this was measured against the
# actual signal: the value is written under the endpoint's FxProperties subkey and
# NOT under Properties, and the endpoint list is full of devices that are unplugged
# or absent, so anything that ignores DeviceState reports on dead hardware.
# Absent in both subkeys means "cannot tell", not "enabled": say so rather than
# crying wolf.
_PKEY_DISABLE_SYSFX = "{1da5d803-d492-4edd-8c23-e0c0ffee7f0e},5"
_PKEY_FRIENDLY_NAME = "{a45c254e-df1c-4efd-8020-67d146a850e0},2"
_DEVICE_STATE_ACTIVE = 1


def _read_sysfx_flag(root, endpoint):
    """Returns 1 (disabled), 0 (enabled) or None (not recorded)."""
    import winreg

    for sub in ("FxProperties", "Properties"):
        try:
            with winreg.OpenKey(root, endpoint + "\\" + sub) as props:
                try:
                    return int(winreg.QueryValueEx(props, _PKEY_DISABLE_SYSFX)[0])
                except FileNotFoundError:
                    continue
        except OSError:
            continue
    return None


def _windows_mic_enhancements_note(in_use_name: str = "") -> tuple:
    """Returns (detail, is_warning). Empty detail means "nothing useful to say"."""
    if platform.system() != "Windows":
        return "", False
    try:
        import winreg

        base = r"SOFTWARE\Microsoft\Windows\CurrentVersion\MMDevices\Audio\Capture"
        active = []
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, base) as root:
            for i in range(winreg.QueryInfoKey(root)[0]):
                endpoint = winreg.EnumKey(root, i)
                try:
                    with winreg.OpenKey(root, endpoint) as key:
                        if int(winreg.QueryValueEx(key, "DeviceState")[0]) != _DEVICE_STATE_ACTIVE:
                            continue
                except OSError:
                    continue

                name = endpoint[:8]
                try:
                    with winreg.OpenKey(root, endpoint + r"\Properties") as props:
                        name = str(winreg.QueryValueEx(props, _PKEY_FRIENDLY_NAME)[0])
                except OSError:
                    pass
                active.append((name, _read_sysfx_flag(root, endpoint)))

        if not active:
            return "", False

        # Endpoint friendly names are short ("Microphone Array") while sounddevice
        # reports the full device string, so match by containment either way.
        lowered = (in_use_name or "").lower()
        mine = [(n, f) for n, f in active if n and (n.lower() in lowered or lowered in n.lower())]
        subject = mine or active
        label = "the mic in use" if mine else f"{len(active)} active endpoint(s)"

        if any(flag == 0 for _, flag in subject):
            on = sorted({n for n, f in subject if f == 0})
            return (f"ON for {', '.join(on)}. "
                    f"Settings > Sound > Input > Audio enhancements", True)
        if all(flag == 1 for _, flag in subject):
            return f"off for {label}", False
        return (f"not recorded for {label}; Windows has not written the flag, "
                f"so this cannot be read from the registry"), False
    except Exception:
        return "", False


def _section_gpu(out: _DoctorOutput) -> int:
    out.write(out.bold("GPU"))
    failures = 0

    try:
        from .config_manager import ConfigManager
        whisper_cfg = ConfigManager(quiet=True).get_whisper_config()
    except Exception as e:
        Check("GPU config").fail(str(e)).print(out)
        out.write()
        return 1

    device = whisper_cfg.get('device', 'cpu')
    compute_type = whisper_cfg.get('compute_type', '?')

    try:
        import ctranslate2
        cuda_count = ctranslate2.get_cuda_device_count()
    except Exception as e:
        Check("CTranslate2 CUDA probe").fail(str(e)).print(out)
        out.write()
        return 1

    if device != 'cuda':
        Check("Device").info(f"{device} (CUDA devices visible: {cuda_count})").print(out)
        if cuda_count:
            Check("Unused GPU").warn(
                f"{cuda_count} CUDA device(s) present but device is '{device}'").print(out)
        out.write()
        return 0

    if cuda_count:
        Check("CUDA devices").ok(str(cuda_count)).print(out)
    else:
        Check("CUDA devices").fail(
            "device is 'cuda' but CTranslate2 sees none; transcription will fall back to CPU").print(out)
        failures += 1

    # A requested compute_type is resolved against what the device supports, so the
    # requested value alone does not tell you what actually runs.
    try:
        supported = sorted(ctranslate2.get_supported_compute_types(device if cuda_count else 'cpu'))
        Check("Compute type").info(f"{compute_type}  (supported: {', '.join(supported)})").print(out)
        if compute_type not in supported:
            Check("Compute type supported").warn(
                f"'{compute_type}' is not in the supported set; it will be substituted").print(out)
    except Exception as e:
        Check("Compute type probe").warn(str(e)).print(out)

    out.write()
    return failures


def _section_model(out: _DoctorOutput) -> int:
    out.write(out.bold("Whisper model cache"))
    failures = 0

    try:
        from .config_manager import ConfigManager
        from .model_registry import ModelRegistry
        cfg = ConfigManager(quiet=True)
        whisper_cfg = cfg.get_whisper_config()
        backend = whisper_cfg.get('backend', 'faster_whisper')
        Check("Whisper backend").info(backend).print(out)
        if backend == 'whisper_cpp':
            try:
                import pywhispercpp  # noqa
                Check("pywhispercpp installed").ok(getattr(pywhispercpp, '__version__', '?')).print(out)
            except ImportError:
                Check("pywhispercpp installed").fail("missing: run pip install pywhispercpp").print(out)
                failures += 1
        streaming_cfg = cfg.get_streaming_config()
        registry = ModelRegistry(
            whisper_models_config=whisper_cfg.get('models', {}),
            streaming_models_config=streaming_cfg.get('models', {}),
        )
        model_key = whisper_cfg.get('model', 'tiny')
        cached = False
        for getter in ('is_cached', 'is_model_cached', 'get_cached_models'):
            if hasattr(registry, getter):
                try:
                    result = getattr(registry, getter)(model_key) if getter != 'get_cached_models' else getattr(registry, getter)()
                    cached = bool(result) if getter != 'get_cached_models' else (model_key in (result or []))
                    break
                except TypeError:
                    continue
        if cached:
            Check(f"Model '{model_key}' cached").ok().print(out)
        else:
            Check(f"Model '{model_key}' cache").info("will download on first use").print(out)
    except Exception as e:
        Check("Model cache check").warn(str(e)).print(out)

    out.write()
    return failures


def _section_hotkeys(out: _DoctorOutput) -> int:
    out.write(out.bold("Hotkeys"))
    failures = 0

    try:
        from .platform import hotkeys  # noqa
        Check("Hotkey backend importable").ok().print(out)
    except Exception as e:
        Check("Hotkey backend importable").fail(str(e)).print(out)
        failures += 1

    if sys.platform == "win32":
        try:
            from .platform.windows import keyboard  # noqa
            Check("Keyboard simulation backend").ok("ctypes SendInput").print(out)
        except Exception as e:
            Check("Keyboard simulation backend").fail(str(e)).print(out)
            failures += 1

    out.write()
    return failures


def _section_postprocess_and_rules(out: _DoctorOutput, probe_live_apis: bool = True) -> int:
    out.write(out.bold("Post-process & app rules"))
    failures = 0

    try:
        from .config_manager import ConfigManager
        cfg = ConfigManager(quiet=True)
        post_cfg = cfg.get_postprocess_config()
        if post_cfg.get('strip_filler_words') or post_cfg.get('capitalize_first') or post_cfg.get('ensure_punctuation'):
            enabled = [k for k in ('strip_filler_words', 'capitalize_first', 'ensure_punctuation') if post_cfg.get(k)]
            Check("Text filters").ok(", ".join(enabled)).print(out)
        else:
            Check("Text filters").info("none enabled").print(out)

        llm_cfg = post_cfg.get('llm') or {}
        if llm_cfg.get('enabled'):
            from .text_postprocess import _provider
            if _provider(llm_cfg) == 'claude':
                failures += _probe_claude(llm_cfg, out, probe_live=probe_live_apis)
            else:
                failures += _probe_ollama(llm_cfg, out)
        else:
            Check("LLM post-edit").info("disabled").print(out)
    except Exception as e:
        Check("Post-process config").warn(str(e)).print(out)

    try:
        from .utils import get_user_app_data_path
        rules_path = Path(get_user_app_data_path()) / "app_rules.yaml"
        if rules_path.exists():
            from ruamel.yaml import YAML
            with open(rules_path, encoding="utf-8") as f:
                data = YAML().load(f) or {}
            count = len((data.get('rules') or []))
            Check("Per-app rules").ok(f"{count} rules in app_rules.yaml").print(out)
        else:
            Check("Per-app rules").info("not yet created").print(out)
    except Exception as e:
        Check("Per-app rules").warn(str(e)).print(out)

    out.write()
    return failures


def _probe_ollama(cfg: dict, out: _DoctorOutput = None) -> int:
    import json
    import urllib.error
    import urllib.request
    endpoint = str(cfg.get('endpoint', 'http://127.0.0.1:11434')).rstrip('/')
    try:
        timeout = float(cfg.get('timeout', 5))
        with urllib.request.urlopen(f"{endpoint}/api/tags", timeout=timeout) as resp:
            data = json.loads(resp.read())
        if not isinstance(data, dict):
            raise ValueError("unexpected response payload (expected JSON object)")
        names = [m.get('name', '') for m in data.get('models', []) if isinstance(m, dict)]
        target = cfg.get('model', 'llama3.2')
        if any(target in n for n in names):
            Check("Ollama post-edit").ok(f"{endpoint} reachable, model '{target}' available").print(out)
            return 0
        Check("Ollama post-edit").warn(f"{endpoint} reachable but '{target}' not pulled").print(out)
        return 1
    except (urllib.error.URLError, OSError, ValueError, http.client.HTTPException) as e:
        Check("Ollama post-edit").fail(f"unreachable or invalid response at {endpoint} ({e})").print(out)
        return 1


# Claude reachability. Costs a real (sub-cent) API call on purpose when
# probe_live is True: a revoked key or blocked network only shows up live.
# Skipped during --bundle-logs so collecting diagnostics never spends credits.
def _probe_claude(cfg: dict, out: _DoctorOutput = None, probe_live: bool = True) -> int:
    key_from_config = bool(cfg.get('claude_api_key'))
    api_key = str(cfg.get('claude_api_key') or os.environ.get('ANTHROPIC_API_KEY') or '').strip()
    model = cfg.get('claude_model') or 'claude-haiku-4-5'
    if not api_key:
        Check("Claude post-edit").fail(
            "no API key (set postprocess.llm.claude_api_key or ANTHROPIC_API_KEY)").print(out)
        return 1
    try:
        import anthropic
    except ImportError:
        Check("Claude post-edit").fail(
            'anthropic not installed (pip install "whisper-local[claude]")').print(out)
        return 1
    source = "config" if key_from_config else "ANTHROPIC_API_KEY"
    if not probe_live:
        Check("Claude post-edit").info(
            f"{model} configured (key from {source}); live API probe skipped").print(out)
        return 0
    try:
        client = anthropic.Anthropic(api_key=api_key,
                                     timeout=float(cfg.get('claude_timeout', 20)),
                                     max_retries=0)
        client.messages.create(model=model, max_tokens=1,
                               messages=[{"role": "user", "content": "ping"}])
        Check("Claude post-edit").ok(f"{model} reachable, key from {source}").print(out)
        return 0
    except Exception as e:
        Check("Claude post-edit").fail(f"{model} call failed ({e})").print(out)
        return 1


def _section_logs(out: _DoctorOutput) -> int:
    out.write(out.bold("Recent log activity"))
    failures = 0

    try:
        from .utils import get_user_app_data_path
        log_path = Path(get_user_app_data_path()) / "app.log"
        if not log_path.exists():
            Check("app.log").info("not yet created").print(out)
            out.write()
            return 0

        size_kb = log_path.stat().st_size / 1024
        Check("app.log size").info(f"{size_kb:.1f} KB").print(out)

        recent_errors = _scan_recent_errors(log_path)
        if recent_errors:
            Check(f"Recent errors (last 200 lines): {len(recent_errors)}").warn().print(out)
            for line in recent_errors[-3:]:
                out.write(f"   {out.dim(line.strip()[:140])}")
        else:
            Check("No recent ERROR/CRITICAL in log").ok().print(out)
    except Exception as e:
        Check("Log scan").warn(str(e)).print(out)

    out.write()
    return failures


def _scan_recent_errors(log_path: Path):
    try:
        with open(log_path, encoding="utf-8", errors="replace") as f:
            tail = f.readlines()[-200:]
    except OSError:
        return []
    return [line for line in tail if " ERROR " in line or " CRITICAL " in line]
