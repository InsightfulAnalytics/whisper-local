import datetime
import json
import logging
import threading
from collections import Counter
from pathlib import Path
from typing import Optional

from .utils import get_user_app_data_path

STATS_FILE = "stats.jsonl"
DAILY_NOTIFY_MARKER = "stats-last-notify.txt"

# Serialise appends — back-to-back deliveries (continuous mode) can write from
# different threads. Append-only, so this is lighter than transcript_log's lock.
_write_lock = threading.Lock()

GREEN = "\033[32m"
DIM = "\033[2m"
BOLD = "\033[1m"
RESET = "\033[0m"

WPM_TYPING_BASELINE = 40
CHARS_PER_WORD = 5

logger = logging.getLogger(__name__)


def _safe_int(value, default=0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _safe_float(value, default=0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def record_transcription(char_count: int, duration_seconds: float, app: Optional[str] = None):
    if char_count <= 0:
        return
    try:
        entry = {
            'ts': datetime.datetime.now().isoformat(timespec='seconds'),
            'chars': char_count,
            'duration_s': round(float(duration_seconds), 2),
            'app': (app or '').lower(),
        }
        path = Path(get_user_app_data_path()) / STATS_FILE
        with _write_lock:
            with open(path, 'a', encoding='utf-8') as f:
                f.write(json.dumps(entry) + '\n')
    except Exception as e:
        logger.debug(f"Stats record failed: {e}")


def _safe_ts(entry: dict) -> str:
    value = entry.get('ts', '')
    return value if isinstance(value, str) else ''


def _parse_entry(line: str) -> Optional[dict]:
    line = line.strip()
    if not line:
        return None
    try:
        entry = json.loads(line)
    except json.JSONDecodeError:
        return None
    return entry if isinstance(entry, dict) else None


def maybe_show_daily_summary(notify_callback) -> Optional[str]:
    today = datetime.date.today().isoformat()
    marker = Path(get_user_app_data_path()) / DAILY_NOTIFY_MARKER

    try:
        last = marker.read_text(encoding='utf-8').strip()
    except OSError:
        last = ''

    if last == today:
        return None

    path = Path(get_user_app_data_path()) / STATS_FILE
    if not path.exists():
        try:
            marker.write_text(today, encoding='utf-8')
        except OSError:
            pass
        return None

    yesterday = (datetime.date.today() - datetime.timedelta(days=1)).isoformat()
    chars = 0
    count = 0
    seconds = 0.0
    try:
        with open(path, encoding='utf-8') as f:
            for line in f:
                entry = _parse_entry(line)
                if entry is None:
                    continue
                if _safe_ts(entry).startswith(yesterday):
                    count += 1
                    chars += _safe_int(entry.get('chars'))
                    seconds += _safe_float(entry.get('duration_s'))
    except OSError:
        return None

    try:
        marker.write_text(today, encoding='utf-8')
    except OSError:
        pass

    if count == 0:
        return None

    words = chars // CHARS_PER_WORD
    minutes_saved = max(0.0, (words / WPM_TYPING_BASELINE) - (seconds / 60))
    msg = f"Yesterday: {count} dictations, {words:,} words, ~{minutes_saved:.0f} min saved"
    try:
        notify_callback(msg)
    except Exception:
        pass
    return msg


def export_transcripts(dest: str) -> int:
    path = Path(get_user_app_data_path()) / STATS_FILE
    if not path.exists():
        print("No transcription history to export.")
        return 1

    dest_path = Path(dest).expanduser().resolve()
    fmt = dest_path.suffix.lower()
    if fmt not in ('.txt', '.md', '.csv'):
        print(f"Unknown extension '{fmt}'. Use .txt, .md, or .csv")
        return 1
    try:
        dest_path.parent.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        print(f"Could not create destination directory: {e}")
        return 1

    entries = []
    with open(path, encoding='utf-8') as f:
        for line in f:
            entry = _parse_entry(line)
            if entry is not None:
                entries.append(entry)

    def _seconds(entry):
        return _safe_float(entry.get('duration_s'))

    def _chars(entry):
        return _safe_int(entry.get('chars'))

    try:
        if fmt == '.csv':
            import csv
            with open(dest_path, 'w', encoding='utf-8', newline='') as f:
                writer = csv.writer(f)
                writer.writerow(['timestamp', 'app', 'duration_seconds', 'characters'])
                for e in entries:
                    writer.writerow([e.get('ts', ''), e.get('app', ''),
                                     _seconds(e), _chars(e)])
        elif fmt == '.md':
            with open(dest_path, 'w', encoding='utf-8') as f:
                f.write(f"# Whisper Local — Transcription Log\n\n")
                f.write(f"| Time | App | Seconds | Chars |\n|---|---|---|---|\n")
                for e in entries:
                    f.write(f"| {e.get('ts','')} | {e.get('app','')} | {_seconds(e):.1f} | {_chars(e)} |\n")
        else:
            with open(dest_path, 'w', encoding='utf-8') as f:
                for e in entries:
                    f.write(f"{e.get('ts','')}\t{e.get('app','')}\t{_seconds(e):.1f}s\t{_chars(e)} chars\n")
    except OSError as e:
        print(f"Write failed: {e}")
        return 1

    print(f"Exported {len(entries)} entries to {dest_path}")
    return 0


def show_stats() -> int:
    path = Path(get_user_app_data_path()) / STATS_FILE
    if not path.exists():
        print("No transcription history yet — go dictate something!")
        return 0

    entries = []
    try:
        with open(path, encoding='utf-8') as f:
            for line in f:
                entry = _parse_entry(line)
                if entry is not None:
                    entries.append(entry)
    except OSError as e:
        print(f"Could not read {path}: {e}")
        return 1

    if not entries:
        print("Stats file is empty.")
        return 0

    total = len(entries)
    total_chars = sum(_safe_int(e.get('chars')) for e in entries)
    total_seconds = sum(_safe_float(e.get('duration_s')) for e in entries)
    words = total_chars // CHARS_PER_WORD
    minutes_typing = words / WPM_TYPING_BASELINE
    minutes_speaking = total_seconds / 60
    saved_minutes = max(0.0, minutes_typing - minutes_speaking)
    avg_wpm = (words / minutes_speaking) if minutes_speaking > 0 else 0

    today = datetime.date.today()
    # Inclusive 7-day window: today and the preceding 6 days.
    week_start = (today - datetime.timedelta(days=6)).isoformat()
    prior_week_start = (today - datetime.timedelta(days=13)).isoformat()
    last_week = [e for e in entries if _safe_ts(e)[:10] >= week_start]
    prior_week = [e for e in entries if prior_week_start <= _safe_ts(e)[:10] < week_start]
    by_app = Counter(e.get('app') or '<unknown>' for e in last_week or entries)

    active_days = set()
    for e in entries:
        day_str = _safe_ts(e)[:10]
        if len(day_str) == 10:
            try:
                datetime.date.fromisoformat(day_str)
            except ValueError:
                continue
            active_days.add(day_str)
    streak, longest_streak = _compute_streaks(active_days, today)

    print(f"\n{BOLD}Whisper Local — Insights{RESET}\n{'=' * 26}\n")
    print(f"{BOLD}Lifetime{RESET}")
    print(f"  {GREEN}{BOLD}{total:>7,}{RESET}  transcriptions")
    print(f"  {GREEN}{BOLD}{total_chars:>7,}{RESET}  characters delivered")
    print(f"  {GREEN}{BOLD}{words:>7,}{RESET}  words")
    print(f"  {GREEN}{BOLD}{avg_wpm:>7.0f}{RESET}  average WPM ({DIM}{minutes_speaking:.1f} min spoken{RESET})")
    print(f"  {GREEN}{BOLD}{saved_minutes:>7.1f}{RESET}  minutes saved vs typing at {WPM_TYPING_BASELINE} wpm")

    print(f"\n{BOLD}Streaks{RESET}")
    print(f"  {GREEN}{BOLD}{streak:>7}{RESET}  current day streak")
    print(f"  {GREEN}{BOLD}{longest_streak:>7}{RESET}  longest day streak")
    print(f"  {GREEN}{BOLD}{len(active_days):>7}{RESET}  total active days")

    print(f"\n{BOLD}This week vs last week{RESET}")
    this_words = sum(_safe_int(e.get('chars')) for e in last_week) // CHARS_PER_WORD
    prior_words = sum(_safe_int(e.get('chars')) for e in prior_week) // CHARS_PER_WORD
    delta = this_words - prior_words
    delta_pct = (delta / prior_words * 100) if prior_words > 0 else None
    delta_str = f"+{delta:,}" if delta >= 0 else f"{delta:,}"
    if delta_pct is not None:
        pct_color = GREEN if delta >= 0 else "\033[31m"
        delta_str += f"  ({pct_color}{delta_pct:+.0f}%{RESET})"
    print(f"  This week:  {len(last_week):>4} sessions, {this_words:>5,} words")
    print(f"  Last week:  {len(prior_week):>4} sessions, {prior_words:>5,} words")
    print(f"  Δ words:    {delta_str}")

    if by_app:
        print(f"\n{BOLD}Top apps (last 7 days){RESET}")
        for app, count in by_app.most_common(8):
            label = app if app else '<unknown>'
            bar_width = max(1, int(count * 30 / by_app.most_common(1)[0][1]))
            bar = '█' * bar_width
            print(f"  {count:>4}  {GREEN}{bar}{RESET}{DIM} {label}{RESET}")

    if entries:
        first_ts = entries[0].get('ts', '?')
        last_ts = entries[-1].get('ts', '?')
        print(f"\n{DIM}First entry: {first_ts}{RESET}")
        print(f"{DIM}Latest entry: {last_ts}{RESET}\n")

    return 0


def _compute_streaks(active_days: set, today: datetime.date) -> tuple:
    parsed_days = []
    for raw in active_days:
        if not isinstance(raw, str):
            continue
        try:
            parsed_days.append(datetime.date.fromisoformat(raw))
        except ValueError:
            continue
    if not parsed_days:
        return 0, 0
    sorted_days = sorted(set(parsed_days))
    valid_set = {d.isoformat() for d in sorted_days}
    longest = 1
    current = 1
    for i in range(1, len(sorted_days)):
        if (sorted_days[i] - sorted_days[i - 1]).days == 1:
            current += 1
            longest = max(longest, current)
        else:
            current = 1

    if today.isoformat() in valid_set:
        cs = 1
        d = today
        while True:
            d -= datetime.timedelta(days=1)
            if d.isoformat() in valid_set:
                cs += 1
            else:
                break
        return cs, longest
    yesterday = (today - datetime.timedelta(days=1)).isoformat()
    if yesterday in valid_set:
        cs = 1
        d = today - datetime.timedelta(days=1)
        while True:
            d -= datetime.timedelta(days=1)
            if d.isoformat() in valid_set:
                cs += 1
            else:
                break
        return cs, longest
    return 0, longest
