# bundle_logs.py
# Creates a redacted diagnostic zip for bug reports. Users running `--bundle-logs`
# (or clicking the tray item) get a single zip they can attach to an issue without
# manually scrubbing usernames or emails. Captures: app.log (last 500 lines),
# rotated logs, user_settings.yaml, last 10 crash dumps from past 7 days, plus
# the live output of --doctor. All paths and emails are regex-redacted before
# writing into the archive.

import datetime
import io
import logging
import os
import re
import sys
import zipfile
from pathlib import Path

from .utils import get_user_app_data_path, get_version

logger = logging.getLogger(__name__)

# Regex pairs applied to every file before zipping. Cover Windows, macOS, and
# Linux user-directory shapes, URL creds, API tokens, and emails.
_REDACTIONS = [
    (re.compile(r'(C:\\Users\\)([^\\]+)', re.IGNORECASE), r'\1<USER>'),
    (re.compile(r'(/Users/)([^/]+)'), r'\1<USER>'),
    (re.compile(r'(/home/)([^/]+)'), r'\1<USER>'),
    # URL credentials (scheme://user:pass@host) applied to EVERY bundled file, so
    # a custom Ollama endpoint with embedded creds is masked in doctor.txt and logs
    # too, not just user_settings.yaml (which _redact_yaml handles separately).
    (re.compile(r'(\bhttps?://)[^/\s:@]+:[^/\s@]+@', re.IGNORECASE), r'\1<REDACTED>@'),
    # Secret-ish query params.
    (re.compile(r'([?&](?:token|key|api[_-]?key|password|secret|access[_-]?token)=)[^&\s]+',
                re.IGNORECASE), r'\1<REDACTED>'),
    # Anthropic API keys and Authorization Bearer headers in logs/tracebacks.
    (re.compile(r'\bsk-ant-[A-Za-z0-9_-]+'), '<REDACTED>'),
    (re.compile(r'(\bBearer\s+)\S+', re.IGNORECASE), r'\1<REDACTED>'),
    # Environment variable assignments leaking keys into logs or crash dumps.
    (re.compile(r'(\b(?:WHISPER_LOCAL_API_KEY|ANTHROPIC_API_KEY)\s*[=:]\s*)("[^"]*"|\'[^\']*\'|[^\s]+)',
                re.IGNORECASE), r'\1<REDACTED>'),
    (re.compile(r'\b[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}\b'), '<EMAIL>'),
]

# Config keys whose values may carry personal context or credentials.
_SENSITIVE_YAML_KEYS = frozenset({
    'hotwords',
    'endpoint',
    'initial_prompt',
    'claude_api_key',
    'api_key',
})

_YAML_KEY_RE = re.compile(r'^(\s*)([A-Za-z0-9_-]+)(\s*:\s*)(.*)$')
_BLOCK_SCALAR_RE = re.compile(r'^[|>][+-]?\d*(?:\s+#.*)?$')


# Sort rotated logs numerically so app.log.1 is always kept before app.log.10.
def _rotated_log_sort_key(path: Path) -> tuple:
    suffix = path.name.rsplit('.', 1)[-1]
    if suffix.isdigit():
        return (0, int(suffix), path.name)
    return (1, 0, path.name)


# Build the diagnostic archive. If output_path is None, write to the cwd with
# a timestamped name. Returns 0 always (the operation is opportunistic: partial
# captures are still useful, so we keep going even if a sub-step fails).
def bundle_logs(output_path: str = None) -> int:
    app_data = Path(get_user_app_data_path())

    if not output_path:
        stamp = datetime.datetime.now().strftime('%Y%m%d-%H%M%S')
        output_path = str(Path.cwd() / f"whisper-local-bundle-{stamp}.zip")

    output = Path(output_path)
    output.parent.mkdir(parents=True, exist_ok=True)

    bundled = []
    with zipfile.ZipFile(output, 'w', zipfile.ZIP_DEFLATED) as zf:
        zf.writestr('about.txt', _build_about())
        bundled.append('about.txt')

        zf.writestr('doctor.txt', _capture_doctor())
        bundled.append('doctor.txt')

        log_path = app_data / 'app.log'
        if log_path.is_file():
            tail = _tail_lines(log_path, 500)
            zf.writestr('app.log', _redact(tail))
            bundled.append('app.log')

        rotated = [p for p in app_data.glob('app.log.*') if p.is_file()]
        for older in sorted(rotated, key=_rotated_log_sort_key)[:2]:
            try:
                content = older.read_text(encoding='utf-8', errors='replace')
                zf.writestr(older.name, _redact(content))
                bundled.append(older.name)
            except Exception:
                pass

        settings = app_data / 'user_settings.yaml'
        if settings.is_file():
            try:
                raw = settings.read_text(encoding='utf-8', errors='replace')
                # Redact YAML structure first so multiline secrets remain intact
                # while _redact_yaml locates their full spans.
                zf.writestr('user_settings.yaml', _redact(_redact_yaml(raw)))
                bundled.append('user_settings.yaml')
            except Exception:
                pass

        crash_dir = app_data / 'crashes'
        if crash_dir.is_dir():
            cutoff = datetime.datetime.now() - datetime.timedelta(days=7)
            crash_files = [p for p in crash_dir.iterdir() if p.is_file()]
            crash_files.sort(key=lambda p: p.stat().st_mtime)
            for crash_file in crash_files[-10:]:
                try:
                    mtime = datetime.datetime.fromtimestamp(crash_file.stat().st_mtime)
                    if mtime < cutoff:
                        continue
                    content = crash_file.read_text(encoding='utf-8', errors='replace')
                    zf.writestr(f'crashes/{crash_file.name}', _redact(content))
                    bundled.append(f'crashes/{crash_file.name}')
                except Exception:
                    pass

    print(f"\n📦 Diagnostic bundle written to: {output}")
    print(f"   {len(bundled)} files included:")
    for f in bundled:
        print(f"   • {f}")
    print("\n   ℹ Redacted: usernames in paths, emails, bearer/API tokens, and sensitive settings")
    print("     (hotwords, endpoint, initial_prompt, api_key, claude_api_key).")
    print("   ℹ Review the zip before sharing if you've enabled log_transcriptions.\n")
    return 0


# Top-level README inside the zip. Tells the recipient (issue triager, the user,
# or a future you) exactly what's inside and how it was redacted.
def _build_about() -> str:
    return (
        f"Whisper Local diagnostic bundle\n"
        f"Generated: {datetime.datetime.now().isoformat()}\n"
        f"Version: {get_version()}\n"
        f"Python: {sys.version}\n"
        f"Platform: {sys.platform}\n\n"
        "Contents:\n"
        "  about.txt           this file\n"
        "  doctor.txt          output of `whisper-local --doctor` (live API probe skipped)\n"
        "  app.log             last ~500 lines of the main log (redacted)\n"
        "  app.log.N           2 most recent rotated logs if present\n"
        "  user_settings.yaml  your settings (redacted)\n"
        "  crashes/*           last 10 crash reports from the past 7 days\n\n"
        "Privacy:\n"
        "  Usernames in paths, bearer/API tokens, and email-shaped strings have been\n"
        "  replaced with placeholders. In user_settings.yaml, hotwords, endpoint,\n"
        "  initial_prompt, api_key, and claude_api_key are masked with <REDACTED>.\n"
        "  Transcript text is NOT in the log unless you enabled\n"
        "  `logging.log_transcriptions: true`. Please review before sharing.\n"
    )


# Runs --doctor into a private StringIO without swapping global sys.stdout,
# and skips live billed API probes so bundling logs never spends credits.
def _capture_doctor() -> str:
    buf = io.StringIO()
    try:
        from .doctor import run_doctor
        run_doctor(stream=buf, probe_live_apis=False)
    except Exception as e:
        buf.write(f"\n[bundle-logs: doctor crashed: {e}]\n")
    return _redact(buf.getvalue())


# Read just the last N lines of a (potentially huge) log file. Bundles get
# attached to GitHub issues which cap at 25 MB total, so we keep this tight.
def _tail_lines(path: Path, n: int) -> str:
    try:
        with open(path, encoding='utf-8', errors='replace') as f:
            lines = f.readlines()
        return ''.join(lines[-n:])
    except Exception as e:
        return f"[bundle-logs: could not read {path}: {e}]"


# Applied to every file we put in the zip. Order doesn't matter because each
# pattern targets distinct sensitive shapes.
def _redact(text: str) -> str:
    for pattern, replacement in _REDACTIONS:
        text = pattern.sub(replacement, text)
    return text


# Scans a YAML quoted scalar fragment starting inside `quote_char` and returns
# `quote_char` if still unclosed at end of line, or None once closed.
def _scan_quote_state(text: str, quote_char: str) -> str | None:
    escaped = False
    for ch in text:
        if escaped:
            escaped = False
            continue
        if quote_char == '"' and ch == '\\':
            escaped = True
            continue
        if ch == quote_char:
            return None
    return quote_char


# Returns True if a flow list line contains an unquoted closing ']'.
def _flow_list_closed(text: str, quote_char: str | None) -> tuple[bool, str | None]:
    escaped = False
    for ch in text:
        if escaped:
            escaped = False
            continue
        if quote_char == '"' and ch == '\\':
            escaped = True
            continue
        if quote_char is not None:
            if ch == quote_char:
                quote_char = None
        else:
            if ch in ('"', "'"):
                quote_char = ch
            elif ch == ']':
                return True, None
    return False, quote_char


# Counts whether a YAML quoted string opened on `value` remains unclosed on
# the same line so multiline quoted secrets are skipped in full.
def _has_unclosed_quote(value: str, quote_char: str) -> bool:
    return _scan_quote_state(value[1:], quote_char) is not None


# Line-by-line YAML redactor that masks sensitive scalar, quoted/multiline,
# flow-list, and block-list values while preserving valid YAML structure.
def _redact_yaml(text: str) -> str:
    lines = text.splitlines(keepends=True)
    out = []
    i = 0
    while i < len(lines):
        line = lines[i]
        stripped = line.rstrip('\r\n')
        newline = line[len(stripped):]
        match = _YAML_KEY_RE.match(stripped)
        if not match or match.group(2) not in _SENSITIVE_YAML_KEYS:
            out.append(line)
            i += 1
            continue

        indent, key, sep, rest = match.groups()
        key_indent = len(indent)
        value = rest.lstrip()

        if key == 'hotwords':
            if value.startswith('['):
                # Flow list (possibly spanning multiple lines until unquoted ']').
                out.append(f"{indent}{key}{sep}[<REDACTED>]{newline}")
                closed, quote_state = _flow_list_closed(value[1:], None)
                i += 1
                while not closed and i < len(lines):
                    closed, quote_state = _flow_list_closed(lines[i], quote_state)
                    i += 1
                continue
            if value == '' or value.startswith('#'):
                # Block list: consume indented items, blanks, and comments.
                out.append(f"{indent}{key}{sep}[<REDACTED>]{newline}")
                i += 1
                while i < len(lines):
                    nxt = lines[i].rstrip('\r\n')
                    if not nxt.strip():
                        out.append(lines[i])
                        i += 1
                        continue
                    nxt_indent = len(nxt) - len(nxt.lstrip())
                    if nxt_indent > key_indent or nxt.lstrip().startswith('-'):
                        if nxt_indent == key_indent and not nxt.lstrip().startswith('-'):
                            break
                        i += 1
                        continue
                    break
                continue

        # Block scalar (|, >, |-, >+).
        if _BLOCK_SCALAR_RE.match(value):
            out.append(f"{indent}{key}{sep}\"<REDACTED>\"{newline}")
            i += 1
            while i < len(lines):
                nxt = lines[i].rstrip('\r\n')
                if not nxt.strip():
                    i += 1
                    continue
                if len(nxt) - len(nxt.lstrip()) > key_indent:
                    i += 1
                    continue
                break
            continue

        # Quoted scalar that may span multiple lines.
        if value and value[0] in ('"', "'") and _has_unclosed_quote(value, value[0]):
            quote_state = _scan_quote_state(value[1:], value[0])
            out.append(f"{indent}{key}{sep}\"<REDACTED>\"{newline}")
            i += 1
            while quote_state is not None and i < len(lines):
                quote_state = _scan_quote_state(lines[i], quote_state)
                i += 1
            continue

        # Single-line scalar (drops any trailing inline comment on the secret line).
        if not value:
            out.append(f"{indent}{key}{sep}{newline}")
            i += 1
            continue

        out.append(f"{indent}{key}{sep}\"<REDACTED>\"{newline}")
        i += 1

    return ''.join(out)
