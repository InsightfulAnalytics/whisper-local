import os
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))


class HotkeyParsingTests(unittest.TestCase):
    def test_parse_hotkey_splits_on_plus(self):
        from whisper_key.utils import parse_hotkey
        self.assertEqual(parse_hotkey("ctrl+a"), ["ctrl", "a"])
        self.assertEqual(parse_hotkey("Ctrl+Shift+F1"), ["ctrl", "shift", "f1"])

    def test_parse_hotkey_handles_empty(self):
        from whisper_key.utils import parse_hotkey
        self.assertEqual(parse_hotkey(""), [])
        self.assertEqual(parse_hotkey(None), [])

    def test_beautify_hotkey_uppercases(self):
        from whisper_key.utils import beautify_hotkey
        self.assertEqual(beautify_hotkey("ctrl+a"), "CTRL+A")
        self.assertEqual(beautify_hotkey(""), "")


class RightAltHotkeyTests(unittest.TestCase):
    # Right Alt arrives with Alt, plus Ctrl where the layout makes it AltGr, and
    # global-hotkeys ignores a hotkey while an unlisted modifier is down.
    def _registered(self, combination):
        import runpy
        from unittest import mock
        library = mock.Mock()  # not installed in CI
        with mock.patch.dict(sys.modules, {"global_hotkeys": library}):
            backend = runpy.run_path(
                str(ROOT / "src" / "whisper_key" / "platform" / "windows" / "hotkeys.py"))
            backend["register"]([[combination, "press", "release", False]])
        return library.register_hotkeys.call_args.args[0]

    def test_right_alt_registers_plain_and_altgr_forms(self):
        self.assertEqual(self._registered("right_alt"), [
            ["alt + right_menu", "press", "release", False],
            ["control + alt + right_menu", "press", "release", False],
        ])

    def test_other_hotkeys_register_once(self):
        self.assertEqual(self._registered("ctrl+win"),
                         [["control + window", "press", "release", False]])


class TrayRestartTests(unittest.TestCase):
    # The Windows launcher sets argv[0] to a path without .exe, so relaunching
    # that path killed the app and started nothing.
    def test_restart_runs_module_and_keeps_flags(self):
        from unittest import mock
        from whisper_key.utils import app_relaunch_command
        with mock.patch.object(sys, "argv", [r"C:\bin\whisper-local", "--test"]):
            self.assertEqual(app_relaunch_command(),
                             [sys.executable, "-P", "-m", "whisper_key.main", "--test"])


class VersionMetadataTests(unittest.TestCase):
    def test_pyproject_has_local_name(self):
        import tomllib
        with open(ROOT / "pyproject.toml", "rb") as f:
            data = tomllib.load(f)
        self.assertEqual(data["project"]["name"], "whisper-local")
        self.assertIn("whisper-local", data["project"]["scripts"])
        self.assertIn("wl", data["project"]["scripts"])

    def test_no_orphan_update_checker(self):
        self.assertFalse((ROOT / "src" / "whisper_key" / "update_checker.py").exists())

    def test_main_does_not_import_update_checker(self):
        main_src = (ROOT / "src" / "whisper_key" / "main.py").read_text(encoding="utf-8")
        self.assertNotIn("update_checker", main_src)
        self.assertNotIn("check_for_updates", main_src)


class VoiceCommandsDefaultsTests(unittest.TestCase):
    def test_no_registry_writes_in_defaults(self):
        defaults = (ROOT / "src" / "whisper_key" / "commands.defaults.yaml").read_text(encoding="utf-8")
        self.assertNotIn("reg add", defaults.lower())


class WhisperBackendTests(unittest.TestCase):
    def test_default_backend_is_faster_whisper(self):
        from ruamel.yaml import YAML
        path = ROOT / "src" / "whisper_key" / "config.defaults.yaml"
        with open(path, encoding="utf-8") as f:
            cfg = YAML().load(f)
        self.assertEqual(cfg["whisper"].get("backend"), "faster_whisper")

    def test_whisper_cpp_module_imports_lazily(self):
        # Import the module — the heavy pywhispercpp import is lazy inside __init__
        from whisper_key import whisper_engine_cpp
        self.assertTrue(hasattr(whisper_engine_cpp, 'WhisperEngineCpp'))

    def test_optional_dep_declared(self):
        import tomllib
        with open(ROOT / "pyproject.toml", "rb") as f:
            data = tomllib.load(f)
        extras = data.get("project", {}).get("optional-dependencies", {})
        self.assertIn("whispercpp", extras)
        self.assertTrue(any("pywhispercpp" in d for d in extras["whispercpp"]))


class InstanceManagerTests(unittest.TestCase):
    def test_exposes_cleanup_pid_file(self):
        src = (ROOT / "src" / "whisper_key" / "instance_manager.py").read_text(encoding="utf-8")
        self.assertIn("def cleanup_pid_file", src)
        self.assertIn("os.kill", src)
        self.assertIn("_wait_for_lock", src)

    def test_main_calls_cleanup_pid_file(self):
        main_src = (ROOT / "src" / "whisper_key" / "main.py").read_text(encoding="utf-8")
        self.assertIn("cleanup_pid_file(instance_name)", main_src)


class TextPostprocessTests(unittest.TestCase):
    def test_strip_filler_words(self):
        from whisper_key.text_postprocess import postprocess
        cfg = {'strip_filler_words': True}
        # "um" always goes. Bare "like" is a real word and stays; see
        # test_transcript_fidelity.py for the full contract.
        self.assertEqual(postprocess("um, hello like world", cfg), "hello like world")
        self.assertEqual(postprocess("hello, like, world", cfg), "hello, world")

    def test_capitalize_first(self):
        from whisper_key.text_postprocess import postprocess
        cfg = {'capitalize_first': True}
        self.assertEqual(postprocess("hello world", cfg), "Hello world")

    def test_ensure_punctuation(self):
        from whisper_key.text_postprocess import postprocess
        cfg = {'ensure_punctuation': True}
        self.assertEqual(postprocess("hello world", cfg), "hello world.")
        self.assertEqual(postprocess("hello world.", cfg), "hello world.")

    def test_postprocess_passthrough_when_empty(self):
        from whisper_key.text_postprocess import postprocess
        self.assertEqual(postprocess("hello", {}), "hello")
        self.assertEqual(postprocess("", {'capitalize_first': True}), "")

    def test_strip_trailing_period(self):
        from whisper_key.text_postprocess import postprocess
        cfg = {'strip_trailing_period': True}
        self.assertEqual(postprocess("hello world.", cfg), "hello world")
        self.assertEqual(postprocess("done.\n", cfg), "done\n")
        self.assertEqual(postprocess("e.g..", cfg), "e.g..")  # don't touch ellipsis-like
        self.assertEqual(postprocess("no period here", cfg), "no period here")

    def test_inline_formatting_basics(self):
        from whisper_key.text_postprocess import postprocess
        cfg = {'inline_formatting': True}
        self.assertEqual(postprocess("hello comma world period", cfg), "hello, world.")
        self.assertEqual(postprocess("what time is it question mark", cfg), "what time is it?")

    def test_inline_formatting_custom_replaces_defaults(self):
        # Custom list replaces the English defaults (non-English use case).
        from whisper_key.text_postprocess import postprocess
        cfg = {
            'inline_formatting': True,
            'inline_formatting_replacements': [
                {'phrase': 'przecinek', 'replacement': ','},
                {'phrase': 'strzałka', 'replacement': '→'},
            ],
        }
        self.assertEqual(postprocess("tekst przecinek dalej", cfg), "tekst, dalej")
        self.assertEqual(postprocess("a strzałka b", cfg), "a → b")
        # English defaults are NOT active in replace mode.
        self.assertEqual(postprocess("hello comma world", cfg), "hello comma world")

    def test_inline_formatting_extend_keeps_defaults(self):
        from whisper_key.text_postprocess import postprocess
        cfg = {
            'inline_formatting': True,
            'inline_formatting_extend': True,
            'inline_formatting_replacements': [{'phrase': 'arrow', 'replacement': '→'}],
        }
        # both the English default AND the custom phrase apply
        self.assertEqual(postprocess("hello comma arrow there", cfg), "hello, → there")

    def test_absorb_cleans_whisper_prosody_punctuation(self):
        # Whisper adds its own commas/periods around spoken cue words; absorb should
        # eat them so the output isn't polluted (Discussion #1 bug report).
        from whisper_key.text_postprocess import postprocess
        cfg = {
            'inline_formatting': True,
            'inline_formatting_absorb_punctuation': True,
            'inline_formatting_replacements': [
                {'phrase': 'comma', 'replacement': ', '},
                {'phrase': 'arrow', 'replacement': ' → '},
            ],
        }
        whisper_out = "Hello, comma, and welcome, arrow. Common greeting."
        self.assertEqual(postprocess(whisper_out, cfg),
                         "Hello, and welcome → Common greeting.")

    def test_absorb_off_leaves_prosody_artifacts(self):
        # Documents that WITHOUT absorb the artifacts remain (opt-in, no regression).
        from whisper_key.text_postprocess import postprocess
        cfg = {
            'inline_formatting': True,
            'inline_formatting_replacements': [{'phrase': 'comma', 'replacement': ','}],
        }
        self.assertIn(",,", postprocess("a, comma, b", cfg))

    def test_absorb_with_builtins_does_not_glue_or_eat_breaks(self):
        # SEC #4: absorb + built-in English cue words must keep spacing and newlines.
        from whisper_key.text_postprocess import postprocess
        cfg = {'inline_formatting': True, 'inline_formatting_absorb_punctuation': True}
        self.assertEqual(postprocess("Hello, comma, world.", cfg), "Hello, world.")
        # "new paragraph" break must survive a following cue's absorb
        out = postprocess("first new paragraph second period", cfg)
        self.assertIn("\n\n", out)

    def test_absorb_respects_word_boundary(self):
        # "comma" must not fire inside "commander"/"Common".
        from whisper_key.text_postprocess import postprocess
        cfg = {
            'inline_formatting': True,
            'inline_formatting_absorb_punctuation': True,
            'inline_formatting_replacements': [{'phrase': 'comma', 'replacement': ', '}],
        }
        out = postprocess("the commander said comma done", cfg)
        self.assertIn("commander", out)
        self.assertNotIn("commaander", out)

    def test_inline_formatting_replacement_is_literal(self):
        # A replacement containing regex-special chars must be inserted literally.
        from whisper_key.text_postprocess import postprocess
        cfg = {
            'inline_formatting': True,
            'inline_formatting_replacements': [{'phrase': 'backref', 'replacement': r'\1\g<0>'}],
        }
        self.assertEqual(postprocess("x backref y", cfg), r"x \1\g<0> y")

    def test_llm_polish_handles_curly_braces_in_text(self):
        from whisper_key.text_postprocess import _llm_polish
        cfg = {'enabled': True, 'endpoint': 'http://127.0.0.1:0', 'timeout': 0.1,
               'prompt': 'Polish:\n\n{text}'}
        result = _llm_polish("config = {a: 1, b: 2}", cfg)
        self.assertEqual(result, '')

    def test_llm_polish_handles_curly_braces_in_prompt(self):
        from whisper_key.text_postprocess import _llm_polish
        cfg = {'enabled': True, 'endpoint': 'http://127.0.0.1:0', 'timeout': 0.1,
               'prompt': 'Format: {format_var} not a placeholder. {text}'}
        result = _llm_polish("hi", cfg)
        self.assertEqual(result, '')

    # The provider switch is the only thing standing between local-only dictation
    # and text leaving the machine, so it gets pinned: claude only when asked for,
    # ollama for anything else, and the prompt template applies to both.
    def test_llm_polish_routes_by_provider(self):
        from whisper_key import text_postprocess as tp
        seen = {}

        def fake_claude(prompt, cfg):
            seen['prompt'] = prompt
            return 'CLOUD'

        original = (tp._claude_generate, tp._ollama_generate)
        tp._claude_generate = fake_claude
        tp._ollama_generate = lambda prompt, cfg: 'LOCAL'
        try:
            self.assertEqual(tp._llm_polish("hi", {'provider': ' Claude ', 'prompt': 'Fix: {text}'}), 'CLOUD')
            self.assertEqual(seen['prompt'], 'Fix: hi')
            self.assertEqual(tp._llm_polish("hi", {'prompt': '{text}'}), 'LOCAL')
            self.assertEqual(tp._llm_polish("hi", {'provider': 'gpt', 'prompt': '{text}'}), 'LOCAL')
        finally:
            tp._claude_generate, tp._ollama_generate = original

    # No API key must degrade to the raw transcript, not raise mid-dictation.
    def test_claude_generate_without_key_returns_empty(self):
        import os
        from whisper_key.text_postprocess import _claude_generate
        saved = os.environ.pop('ANTHROPIC_API_KEY', None)
        try:
            self.assertEqual(_claude_generate("hi", {}), '')
        finally:
            if saved is not None:
                os.environ['ANTHROPIC_API_KEY'] = saved

    # Upgraders keep a postprocess.ollama block; it must carry over, not get pruned
    # as an unknown key (which would silently switch AI polish off).
    def test_ollama_key_migrates_to_llm(self):
        import logging
        from whisper_key.config_manager import _migrate_ollama_key
        log = logging.getLogger('migrate-test')

        cfg = {'postprocess': {'ollama': {'enabled': True, 'model': 'qwen'}}}
        _migrate_ollama_key(cfg, log)
        self.assertEqual(cfg['postprocess']['llm'], {'enabled': True, 'model': 'qwen'})
        self.assertNotIn('ollama', cfg['postprocess'])

        # A config that already has the new key wins; the stale block is ignored.
        cfg = {'postprocess': {'llm': {'model': 'new'}, 'ollama': {'model': 'old'}}}
        _migrate_ollama_key(cfg, log)
        self.assertEqual(cfg['postprocess']['llm']['model'], 'new')


    # --- Post-transcription replacements (correction-learning backing store) ---
    def test_replacement_literal_whole_word(self):
        from whisper_key.text_postprocess import postprocess
        cfg = {'replacements': [{'from': 'see translate two', 'to': 'CTranslate2'}]}
        self.assertEqual(postprocess("we use see translate two here", cfg),
                         "we use CTranslate2 here")

    def test_replacement_whole_word_does_not_match_substring(self):
        from whisper_key.text_postprocess import postprocess
        cfg = {'replacements': [{'from': 'cat', 'to': 'dog'}]}
        self.assertEqual(postprocess("the category cat", cfg), "the category dog")

    def test_replacement_case_insensitive_by_default(self):
        from whisper_key.text_postprocess import postprocess
        cfg = {'replacements': [{'from': 'my sequel', 'to': 'MySQL'}]}
        self.assertEqual(postprocess("I love My Sequel", cfg), "I love MySQL")

    def test_replacement_to_text_is_literal(self):
        # Replacement text with regex-special chars is inserted verbatim.
        from whisper_key.text_postprocess import postprocess
        cfg = {'replacements': [{'from': 'foo', 'to': r'\1$&'}]}
        self.assertEqual(postprocess("a foo b", cfg), r"a \1$& b")

    def test_replacement_invalid_regex_is_skipped(self):
        from whisper_key.text_postprocess import postprocess
        cfg = {'replacements': [{'from': '(unclosed', 'to': 'x', 'regex': True}]}
        # Must not raise; text passes through unchanged.
        self.assertEqual(postprocess("hello (unclosed world", cfg),
                         "hello (unclosed world")

    def test_replacement_matches_punctuation_edged_terms(self):
        # Regression: \b…\b silently dropped C++ / C# / .NET (non-word edges).
        from whisper_key.text_postprocess import postprocess
        cfg = {'replacements': [
            {'from': 'C++', 'to': 'CPP'},
            {'from': '.NET', 'to': 'dotnet'},
        ]}
        self.assertEqual(postprocess("I love C++ and .NET here", cfg),
                         "I love CPP and dotnet here")

    def test_replacement_whole_word_still_holds_for_normal_terms(self):
        from whisper_key.text_postprocess import postprocess
        cfg = {'replacements': [{'from': 'cat', 'to': 'dog'}]}
        self.assertEqual(postprocess("category cat scatter", cfg),
                         "category dog scatter")

    # --- Deterministic smart formatting ---
    def test_smart_formatting_times(self):
        from whisper_key.text_postprocess import postprocess
        cfg = {'smart_formatting': {'times': True}}
        self.assertEqual(postprocess("meet at 3 p.m. sharp", cfg), "meet at 3 PM sharp")
        self.assertEqual(postprocess("call at 3:30pm", cfg), "call at 3:30 PM")

    def test_smart_formatting_times_does_not_touch_words(self):
        from whisper_key.text_postprocess import postprocess
        cfg = {'smart_formatting': {'times': True}}
        self.assertEqual(postprocess("spam and jam", cfg), "spam and jam")

    def test_smart_formatting_times_ignores_digit_suffixed_token(self):
        # Regression: "pm2.5" must not be mangled into a time.
        from whisper_key.text_postprocess import postprocess
        cfg = {'smart_formatting': {'times': True}}
        self.assertEqual(postprocess("pm2.5 was high at 3 pm2 station", cfg),
                         "pm2.5 was high at 3 pm2 station")

    def test_smart_formatting_email(self):
        from whisper_key.text_postprocess import postprocess
        cfg = {'smart_formatting': {'emails': True}}
        self.assertEqual(postprocess("email john at example dot com please", cfg),
                         "email john@example.com please")

    def test_smart_formatting_email_ignores_plain_prose(self):
        from whisper_key.text_postprocess import postprocess
        cfg = {'smart_formatting': {'emails': True}}
        self.assertEqual(postprocess("let us meet at noon", cfg), "let us meet at noon")

    def test_smart_formatting_url(self):
        from whisper_key.text_postprocess import postprocess
        cfg = {'smart_formatting': {'urls': True}}
        self.assertEqual(postprocess("go to example dot com now", cfg),
                         "go to example.com now")

    def test_smart_formatting_off_by_default(self):
        from whisper_key.text_postprocess import postprocess
        # No smart_formatting key → spoken forms left untouched.
        self.assertEqual(postprocess("john at example dot com", {'inline_formatting': False}),
                         "john at example dot com")

    # --- Voice editing ("scratch that") ---
    def test_voice_editing_scratch_that(self):
        from whisper_key.text_postprocess import postprocess
        cfg = {'voice_editing': True}
        self.assertEqual(postprocess("book the flight. scratch that cancel it", cfg),
                         "book the flight. cancel it")

    def test_voice_editing_delete_and_strike_variants(self):
        from whisper_key.text_postprocess import postprocess
        cfg = {'voice_editing': True}
        self.assertEqual(postprocess("hello world delete that", cfg), "")  # nothing survives
        self.assertEqual(postprocess("first. junk here strike that", cfg), "first.")

    def test_voice_editing_off_leaves_phrase(self):
        from whisper_key.text_postprocess import postprocess
        self.assertEqual(postprocess("please scratch that itch", {'voice_editing': False}),
                         "please scratch that itch")

    def test_malformed_config_sections_do_not_crash(self):
        # A hand-edited user_settings.yaml can put a scalar where a mapping/list
        # belongs. That's a config mistake, but it must never take down the
        # transcription pipeline — degrade to "feature off" instead.
        from whisper_key.text_postprocess import postprocess
        for bad in (
            {'smart_formatting': 'not-a-dict'},
            {'smart_formatting': True},
            {'llm': 'not-a-dict'},
            {'replacements': 'not-a-list'},
            {'replacements': [None, 42, 'str', {'no_from_key': 1}]},
            {'inline_formatting': True, 'inline_formatting_replacements': 'nope'},
        ):
            self.assertEqual(postprocess("some text here", bad), "some text here",
                             f"malformed config mishandled: {bad}")

    def test_long_transcript_postprocesses_quickly(self):
        # Regression: both the absorb pass and voice editing used to be O(n^2)
        # (a lazy leading scan / a re-scanned leading run), taking 6-13 s on a
        # long dictation and appearing to freeze the app. Both are linear now;
        # this budget is ~100x the measured time, so it only fires on a genuine
        # complexity regression, not on slow CI hardware.
        import time
        from whisper_key.text_postprocess import postprocess
        text = "comma " * 3000 + "scratch that " * 200 + "word " * 3000
        cfg = {
            'inline_formatting': True,
            'inline_formatting_absorb_punctuation': True,
            'voice_editing': True,
            'smart_formatting': {'times': True, 'emails': True, 'urls': True},
        }
        started = time.perf_counter()
        postprocess(text, cfg)
        elapsed = time.perf_counter() - started
        self.assertLess(elapsed, 2.0,
                        f"post-processing a {len(text)}-char transcript took {elapsed:.2f}s "
                        "— suspect an O(n^2) regression in absorb or voice editing")

    def test_absorb_equivalence_on_representative_inputs(self):
        # The absorb pass was rewritten from a regex to find-then-expand; these
        # pin the exact behaviour that rewrite had to preserve.
        from whisper_key.text_postprocess import postprocess
        cfg = {'inline_formatting': True, 'inline_formatting_absorb_punctuation': True,
               'inline_formatting_replacements': [{'phrase': 'comma', 'replacement': ', '},
                                                  {'phrase': 'arrow', 'replacement': ' -> '}]}
        self.assertEqual(postprocess("Hello, comma, world.", cfg), "Hello, world.")
        self.assertEqual(postprocess("a arrow b", cfg), "a -> b")
        # Two spoken cues in a row yield two symbols — matches the pre-rewrite
        # behaviour exactly (verified by differential test against the old impl).
        self.assertEqual(postprocess("x comma comma y", cfg), "x,, y")
        self.assertEqual(postprocess("a,,, comma ,,, b", cfg), "a, b")
        self.assertEqual(postprocess("no cues here", cfg), "no cues here")

    def test_voice_editing_preserves_line_break_after_command(self):
        # Regression: the trailing class must not eat the newline separating the
        # scratched clause from the next line.
        from whisper_key.text_postprocess import postprocess
        cfg = {'voice_editing': True}
        self.assertEqual(postprocess("alpha. beta scratch that\ngamma", cfg),
                         "alpha.\ngamma")


class OllamaTimeoutTests(unittest.TestCase):
    # Every dictation waits on this call, so an unreachable host must fail fast
    # while a reachable but slow one (a cold model load) still gets its full time.

    # One-shot local Ollama stand-in that answers after `delay` seconds.
    def _slow_server(self, delay):
        import json
        import threading
        import time
        from http.server import BaseHTTPRequestHandler, HTTPServer

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                self.rfile.read(int(self.headers['Content-Length']))
                time.sleep(delay)
                body = json.dumps({'response': 'Polished.'}).encode('utf-8')
                try:
                    self.send_response(200)
                    self.send_header('Content-Length', str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                except ConnectionError:
                    pass  # the client already gave up, which is what the timeout test wants

            def log_message(self, *args):
                pass

        server = HTTPServer(('127.0.0.1', 0), Handler)
        threading.Thread(target=server.handle_request, daemon=True).start()
        self.addCleanup(server.server_close)
        return f"http://127.0.0.1:{server.server_port}"

    def test_unreachable_host_gives_up_at_connect_timeout(self):
        import time
        from whisper_key.text_postprocess import _ollama_generate
        # TEST-NET-1 is never routed: the connect either blackholes or fails at once
        cfg = {'endpoint': 'http://192.0.2.1:11434', 'timeout': 60, 'connect_timeout': 1}
        started = time.monotonic()
        self.assertEqual(_ollama_generate("hi", cfg), '')
        self.assertLess(time.monotonic() - started, 5)

    def test_slow_reply_is_not_cut_off_by_connect_timeout(self):
        from whisper_key.text_postprocess import _ollama_generate
        cfg = {'endpoint': self._slow_server(1.5), 'timeout': 10, 'connect_timeout': 0.5}
        self.assertEqual(_ollama_generate("hi", cfg), 'Polished.')

    def test_reply_slower_than_timeout_falls_back(self):
        from whisper_key.text_postprocess import _ollama_generate
        cfg = {'endpoint': self._slow_server(2), 'timeout': 0.5, 'connect_timeout': 2}
        self.assertEqual(_ollama_generate("hi", cfg), '')


class CorrectionsTests(unittest.TestCase):
    # Correction persistence (postprocess.replacements) — the learning-loop store.
    def _with_temp_settings(self):
        import tempfile
        import unittest.mock as mock
        d = tempfile.mkdtemp()
        from whisper_key import corrections as cmod
        patcher = mock.patch.object(cmod, 'get_user_app_data_path', return_value=d)
        patcher.start()
        self.addCleanup(patcher.stop)
        return cmod, d

    def test_add_and_list_replacement(self):
        cmod, _ = self._with_temp_settings()
        self.assertTrue(cmod.add_replacement('see translate two', 'CTranslate2'))
        items = cmod.list_replacements()
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]['from'], 'see translate two')
        self.assertEqual(items[0]['to'], 'CTranslate2')

    def test_add_replacement_rejects_empty_and_noop(self):
        cmod, _ = self._with_temp_settings()
        self.assertFalse(cmod.add_replacement('', 'x'))
        self.assertFalse(cmod.add_replacement('same', 'same'))
        self.assertEqual(cmod.list_replacements(), [])

    def test_add_replacement_updates_existing_from(self):
        cmod, _ = self._with_temp_settings()
        cmod.add_replacement('foo', 'bar')
        self.assertTrue(cmod.add_replacement('foo', 'baz'))  # same from, new to → update
        items = cmod.list_replacements()
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]['to'], 'baz')

    def test_add_replacement_dedupes_identical(self):
        cmod, _ = self._with_temp_settings()
        cmod.add_replacement('foo', 'bar')
        self.assertFalse(cmod.add_replacement('foo', 'bar'))  # exact dup → no-op
        self.assertEqual(len(cmod.list_replacements()), 1)

    def test_add_replacement_updates_case_insensitively(self):
        # "teh" and "Teh" must not create two rules that both fire (matching is
        # case-insensitive), so adding a case variant updates in place.
        cmod, _ = self._with_temp_settings()
        cmod.add_replacement('Teh', 'The')
        self.assertTrue(cmod.add_replacement('teh', 'THE'))
        items = cmod.list_replacements()
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]['to'], 'THE')

    def test_saved_correction_is_applied_by_postprocess(self):
        # End-to-end: what corrections.py writes must be consumable by postprocess.
        cmod, _ = self._with_temp_settings()
        cmod.add_replacement('my sequel', 'MySQL')
        from whisper_key.text_postprocess import postprocess
        cfg = {'replacements': cmod.list_replacements()}
        self.assertEqual(postprocess('I use my sequel daily', cfg), 'I use MySQL daily')


class HotwordSuggestTests(unittest.TestCase):
    def test_suggest_picks_frequent_proper_nouns(self):
        from whisper_key.dictionary import suggest_hotwords
        texts = [
            "We deployed Kubernetes today.",
            "The Kubernetes cluster is fine. Kubernetes again.",
            "I love Kubernetes and also PostgreSQL.",
        ]
        got = dict(suggest_hotwords(texts, min_count=3))
        self.assertIn('Kubernetes', got)
        self.assertEqual(got['Kubernetes'], 3)  # sentence-initial one not counted

    def test_suggest_excludes_known_hotwords(self):
        from whisper_key.dictionary import suggest_hotwords
        texts = ["Use Redis now.", "Redis is great with Redis.", "More Redis here."]
        got = dict(suggest_hotwords(texts, known={'redis'}, min_count=2))
        self.assertNotIn('Redis', got)

    def test_suggest_ignores_plain_sentence_starts(self):
        from whisper_key.dictionary import suggest_hotwords
        texts = ["Today was good.", "Today is better.", "Today we ship."]
        # "Today" only ever appears sentence-initial → not a suggestion.
        self.assertEqual(suggest_hotwords(texts, min_count=2), [])


class AppRulesShapeTests(unittest.TestCase):
    def test_defaults_yaml_is_valid(self):
        from ruamel.yaml import YAML
        path = ROOT / "src" / "whisper_key" / "app_rules.defaults.yaml"
        self.assertTrue(path.exists())
        with open(path, encoding="utf-8") as f:
            data = YAML().load(f)
        self.assertIn('rules', data)
        self.assertIsInstance(data['rules'], list)
        for rule in data['rules']:
            self.assertIn('match', rule)


class AppRulesFormattingTests(unittest.TestCase):
    def test_formatting_overrides_extracts_only_format_keys(self):
        from whisper_key.app_rules import formatting_overrides
        rule = {
            'match': ['code.exe'],
            'auto_paste': False,          # delivery key, not a formatting key
            'capitalize_first': False,
            'ensure_punctuation': False,
        }
        self.assertEqual(
            formatting_overrides(rule),
            {'capitalize_first': False, 'ensure_punctuation': False},
        )

    def test_formatting_overrides_empty_and_none(self):
        from whisper_key.app_rules import formatting_overrides
        self.assertEqual(formatting_overrides(None), {})
        self.assertEqual(formatting_overrides({'match': ['x'], 'auto_send': True}), {})

    def test_merge_overrides_global_postprocess(self):
        # Simulate the pipeline merge: rule formatting overrides global config.
        from whisper_key.app_rules import formatting_overrides
        global_cfg = {'capitalize_first': True, 'ensure_punctuation': True, 'inline_formatting': True}
        rule = {'capitalize_first': False, 'ensure_punctuation': False}
        merged = {**global_cfg, **formatting_overrides(rule)}
        self.assertFalse(merged['capitalize_first'])
        self.assertFalse(merged['ensure_punctuation'])
        self.assertTrue(merged['inline_formatting'])  # untouched key inherited


class TransformsShapeTests(unittest.TestCase):
    def test_defaults_yaml_is_valid(self):
        from ruamel.yaml import YAML
        path = ROOT / "src" / "whisper_key" / "transforms.defaults.yaml"
        self.assertTrue(path.exists())
        with open(path, encoding="utf-8") as f:
            data = YAML().load(f)
        self.assertIn('transforms', data)
        for t in data['transforms']:
            self.assertIn('name', t)
            self.assertIn('prompt', t)

    def test_transforms_manager_loads(self):
        from whisper_key.transforms import TransformsManager
        tm = TransformsManager()
        names = [t.get('name') for t in tm.list_transforms()]
        self.assertIn('polish', names)
        self.assertIn('prompt-engineer', names)


class StreakComputationTests(unittest.TestCase):
    def test_streak_basic(self):
        import datetime
        from whisper_key.stats import _compute_streaks
        today = datetime.date(2026, 5, 18)
        active = {
            '2026-05-18', '2026-05-17', '2026-05-16',
            '2026-05-10', '2026-05-09',
        }
        current, longest = _compute_streaks(active, today)
        self.assertEqual(current, 3)
        self.assertEqual(longest, 3)

    def test_streak_breaks_yesterday(self):
        import datetime
        from whisper_key.stats import _compute_streaks
        today = datetime.date(2026, 5, 18)
        active = {'2026-05-10'}
        current, longest = _compute_streaks(active, today)
        self.assertEqual(current, 0)
        self.assertEqual(longest, 1)


class ProfilesShapeTests(unittest.TestCase):
    def test_defaults_yaml_is_valid(self):
        from ruamel.yaml import YAML
        path = ROOT / "src" / "whisper_key" / "profiles.defaults.yaml"
        self.assertTrue(path.exists())
        with open(path, encoding="utf-8") as f:
            data = YAML().load(f)
        self.assertIn('profiles', data)
        self.assertIn('dictation', data['profiles'])


class UtilsTests(unittest.TestCase):
    def test_resolve_asset_path_relative(self):
        from whisper_key.utils import resolve_asset_path
        result = resolve_asset_path("config.defaults.yaml")
        self.assertTrue(result.endswith("config.defaults.yaml"))

    def test_resolve_asset_path_absolute_passthrough(self):
        from whisper_key.utils import resolve_asset_path
        absolute = os.path.abspath(__file__)
        self.assertEqual(resolve_asset_path(absolute), absolute)

    # A module started from a folder holding a planted json.py must still get
    # the real json: -P keeps that folder off the child's import path.
    def test_python_module_command_ignores_the_working_folder(self):
        import subprocess
        import tempfile
        from whisper_key.utils import python_module_command
        with tempfile.TemporaryDirectory() as folder:
            Path(folder, 'json.py').write_text('raise SystemExit("planted json.py ran")\n')
            result = subprocess.run(python_module_command('json.tool'), cwd=folder,
                                    input='{"a": 1}', capture_output=True, text=True)
        self.assertNotIn('planted', result.stdout + result.stderr)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('"a": 1', result.stdout)


# Windows hands stdout the legacy cp1252 codepage whenever it is a pipe rather
# than a console, and the app prints non-ASCII status glyphs. Without the guard
# in the package __init__ the first such print raises UnicodeEncodeError and
# takes the whole run down. CI is exactly this environment, which is how it was
# found, so pin the behaviour here.
class ConsoleEncodingTests(unittest.TestCase):
    # Build a stdout that behaves like a redirected Windows pipe.
    def _cp1252_stdout(self):
        import io
        return io.TextIOWrapper(io.BytesIO(), encoding='cp1252', errors='strict')

    def test_glyph_print_survives_cp1252_stdout(self):
        import contextlib
        from whisper_key.utils import ensure_utf8_console

        stream = self._cp1252_stdout()
        with contextlib.redirect_stdout(stream):
            ensure_utf8_console()
            print("⚠ warning")
        stream.flush()
        self.assertIn("warning", stream.buffer.getvalue().decode('utf-8'))

    def test_ollama_migration_message_survives_cp1252_stdout(self):
        import contextlib
        import logging
        from whisper_key.utils import ensure_utf8_console
        from whisper_key.config_manager import _migrate_ollama_key

        cfg = {'postprocess': {'ollama': {'enabled': True}}}
        stream = self._cp1252_stdout()
        with contextlib.redirect_stdout(stream):
            ensure_utf8_console()
            _migrate_ollama_key(cfg, logging.getLogger('cp1252-test'))
        self.assertEqual(cfg['postprocess']['llm'], {'enabled': True})

    # A harness that swaps in StringIO leaves no reconfigure() to call; the guard
    # must no-op rather than raise.
    def test_no_reconfigure_is_not_an_error(self):
        import contextlib
        import io
        from whisper_key.utils import ensure_utf8_console

        with contextlib.redirect_stdout(io.StringIO()):
            ensure_utf8_console()


class NoiseSuppresionTests(unittest.TestCase):
    def test_passthrough_without_noisereduce(self):
        import sys
        import unittest.mock as mock
        import numpy as np
        sys.modules.pop('whisper_key.noise_suppression', None)
        import importlib
        with mock.patch.dict(sys.modules, {'noisereduce': None}):
            import whisper_key.noise_suppression as ns_mod
            importlib.reload(ns_mod)
            audio = np.zeros(16000, dtype=np.float32)
            result = ns_mod.apply_noise_reduction(audio, 16000, 0.75)
            np.testing.assert_array_equal(result, audio)

    def test_config_in_defaults(self):
        from ruamel.yaml import YAML
        path = ROOT / "src" / "whisper_key" / "config.defaults.yaml"
        with open(path, encoding="utf-8") as f:
            cfg = YAML().load(f)
        ns = cfg["audio"]["noise_suppression"]
        self.assertFalse(ns["enabled"])
        self.assertAlmostEqual(float(ns["strength"]), 0.75, places=2)


class UpdateCheckTests(unittest.TestCase):
    def test_is_newer_basic(self):
        from whisper_key.update_check import _is_newer
        self.assertTrue(_is_newer("1.0.0", "0.9.0"))
        self.assertFalse(_is_newer("0.9.0", "1.0.0"))
        self.assertFalse(_is_newer("0.9.0", "0.9.0"))

    def test_no_network_when_disabled(self):
        import unittest.mock as mock
        from whisper_key.update_check import maybe_check_for_update
        with mock.patch('whisper_key.update_check._check_in_background') as m:
            maybe_check_for_update(lambda _: None, {'enabled': False})
            m.assert_not_called()

    def test_update_check_in_config_defaults(self):
        from ruamel.yaml import YAML
        path = ROOT / "src" / "whisper_key" / "config.defaults.yaml"
        with open(path, encoding="utf-8") as f:
            cfg = YAML().load(f)
        self.assertIn("update_check", cfg)
        self.assertFalse(cfg["update_check"]["enabled"])


class TranscriptLogTests(unittest.TestCase):
    def test_record_and_load(self):
        import tempfile
        import unittest.mock as mock
        from whisper_key import transcript_log
        with tempfile.TemporaryDirectory() as tmpdir:
            with mock.patch('whisper_key.transcript_log.get_user_app_data_path', return_value=tmpdir):
                transcript_log.record_transcript("Hello world", app="test.exe", duration_s=1.5)
                entries = transcript_log.load_transcripts()
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0]["text"], "Hello world")
        self.assertEqual(entries[0]["app"], "test.exe")

    def test_empty_text_not_logged(self):
        import tempfile
        import unittest.mock as mock
        from whisper_key import transcript_log
        with tempfile.TemporaryDirectory() as tmpdir:
            with mock.patch('whisper_key.transcript_log.get_user_app_data_path', return_value=tmpdir):
                transcript_log.record_transcript("", app="test.exe")
                entries = transcript_log.load_transcripts()
        self.assertEqual(len(entries), 0)


class SettingsUiModuleTests(unittest.TestCase):
    def test_module_importable(self):
        from whisper_key import settings_ui
        self.assertTrue(hasattr(settings_ui, 'run_settings_window'))


class OnboardingBannerTests(unittest.TestCase):
    # UX #4b: the first-launch banner must reflect the user's ACTUAL configured
    # hotkeys (and notify message), not hardcoded Windows defaults.
    def test_banner_uses_supplied_hotkeys(self):
        import io
        import contextlib
        import unittest.mock as mock
        from whisper_key import onboarding_tutorial
        seen = {}

        def fake_notify(msg):
            seen['notify'] = msg

        buf = io.StringIO()
        with mock.patch.object(onboarding_tutorial, 'mark_complete', lambda: None):
            with contextlib.redirect_stdout(buf):
                onboarding_tutorial.show_console_welcome(
                    hotkeys={'record': 'F9', 'rephrase': 'F10', 'command': 'F11',
                             'cancel': 'F12', 'pause': 'F8'},
                    notify=fake_notify,
                )
        out = buf.getvalue()
        self.assertIn('F9', out)
        self.assertIn('F10', out)
        self.assertNotIn('Ctrl+Win', out)  # no leaked default
        self.assertEqual(seen.get('notify'), 'Welcome! Hold F9 to start dictating.')


class PostprocessHotReloadTests(unittest.TestCase):
    # UX #1/#3: editing postprocess in user_settings.yaml applies on next dictation
    # (get_postprocess_config) without an app restart.
    def test_postprocess_reloads_on_file_change(self):
        import os
        import tempfile
        import unittest.mock as mock
        from ruamel.yaml import YAML
        # Import the submodule object so patch.object resolves it without relying
        # on it already being an attribute of the package (string-target patches
        # fail under a fresh `unittest` run where nothing imported it first).
        # config_manager pulls `.platform`, which eagerly imports the OS-specific
        # backend (win32api / AppKit) — absent in the lean CI env, so skip there.
        try:
            from whisper_key import config_manager as cm_mod
        except Exception:
            self.skipTest("config_manager not importable on this platform")
        with tempfile.TemporaryDirectory() as d:
            with mock.patch.object(cm_mod, 'get_user_app_data_path', return_value=d):
                cm = cm_mod.ConfigManager(quiet=True)
                self.assertFalse(cm.get_postprocess_config().get('strip_filler_words'))
                sp = os.path.join(d, 'user_settings.yaml')
                base_ns = os.stat(sp).st_mtime_ns
                with open(sp, 'w', encoding='utf-8') as f:
                    YAML().dump({'postprocess': {'strip_filler_words': True}}, f)
                newer_ns = base_ns + 10 * 10**9  # guarantee a newer mtime
                os.utime(sp, ns=(newer_ns, newer_ns))
                self.assertTrue(cm.get_postprocess_config().get('strip_filler_words'))


class SettingsResetTests(unittest.TestCase):
    # SEC #1: "Reset to defaults" promises hotwords survive — verify they do.
    def test_reset_preserves_hotwords(self):
        import tempfile, os
        from ruamel.yaml import YAML
        from whisper_key.settings_ui import reset_settings_preserving_hotwords
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, 'user_settings.yaml')
            with open(path, 'w', encoding='utf-8') as f:
                YAML().dump({'whisper': {'model': 'small', 'hotwords': ['Kubernetes', 'InsightfulAnalytics']},
                             'clipboard': {'auto_paste': False}}, f)
            preserved = reset_settings_preserving_hotwords(path)
            self.assertEqual(preserved, ['Kubernetes', 'InsightfulAnalytics'])
            with open(path, encoding='utf-8') as f:
                after = YAML().load(f)
            # hotwords kept, everything else gone (back to defaults)
            self.assertEqual(list(after['whisper']['hotwords']), ['Kubernetes', 'InsightfulAnalytics'])
            self.assertNotIn('clipboard', after)
            self.assertNotIn('model', after['whisper'])

    def test_reset_with_no_hotwords_removes_file(self):
        import tempfile, os
        from ruamel.yaml import YAML
        from whisper_key.settings_ui import reset_settings_preserving_hotwords
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, 'user_settings.yaml')
            with open(path, 'w', encoding='utf-8') as f:
                YAML().dump({'clipboard': {'auto_paste': False}}, f)
            self.assertEqual(reset_settings_preserving_hotwords(path), [])
            self.assertFalse(os.path.exists(path))  # clean wipe when nothing to keep


class HistoryWindowModuleTests(unittest.TestCase):
    def test_module_importable(self):
        from whisper_key import history_window
        self.assertTrue(hasattr(history_window, 'show_history'))

    # `--history` is the whole process, so with block=True the window must have
    # run and closed before show_history returns. On a daemon thread it died with
    # the process half a second after opening.
    def test_block_runs_the_window_before_returning(self):
        import unittest.mock as mock
        from whisper_key import history_window
        fake_tk = mock.MagicMock()
        with mock.patch.dict(sys.modules, {'tkinter': fake_tk, 'pyperclip': mock.MagicMock()}), \
                mock.patch('whisper_key.transcript_log.load_transcripts', return_value=[]):
            history_window.show_history(block=True)
        fake_tk.Tk.return_value.mainloop.assert_called_once()
        self.assertIsNone(history_window._instance)


class PartialInitShutdownTests(unittest.TestCase):
    # Regression for the 2026-07-06 field crash: audio setup failed (no mic),
    # then shutdown() crashed on audio_recorder=None, burying the real error.
    def test_shutdown_tolerates_missing_audio_recorder(self):
        try:
            from whisper_key.state_manager import StateManager
        except ImportError:
            self.skipTest("state_manager deps not installed in this environment")
        from unittest import mock
        sm = StateManager.__new__(StateManager)  # skip __init__ — simulate partial construction
        sm.audio_recorder = None
        sm.indicators = None
        sm.system_tray = mock.Mock()
        sm.shutdown()  # must not raise
        sm.system_tray.stop.assert_called_once()

    def test_no_default_input_device_raises_friendly_error(self):
        try:
            from whisper_key import audio_recorder as ar_mod
        except ImportError:
            self.skipTest("sounddevice not installed in this environment")
        import logging
        from unittest import mock
        ar = ar_mod.AudioRecorder.__new__(ar_mod.AudioRecorder)
        ar.device = None
        ar.logger = logging.getLogger("test")
        # PortAudio's exact behavior when no default input exists (device -1)
        with mock.patch.object(ar_mod.sd, 'query_devices',
                               side_effect=ar_mod.sd.PortAudioError("Error querying device -1")):
            with self.assertRaises(RuntimeError) as ctx:
                ar._test_audio_source()
        self.assertIn("microphone", str(ctx.exception).lower())


# Load platform/windows/app.py in isolation, bypassing the platform package
# __init__ chain (which eagerly imports the full Windows stack: global_hotkeys,
# pystray, Pillow, ...). app.py itself only needs msvcrt/os plus a lazy win32api,
# so these crash-guard tests can run in the tight smoke env with just pywin32.
def _load_windows_app():
    import importlib.util
    path = ROOT / "src" / "whisper_key" / "platform" / "windows" / "app.py"
    spec = importlib.util.spec_from_file_location("whisper_key_win_app_isolated", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class NativeRuntimeCheckTests(unittest.TestCase):
    # Guards the MSVC-runtime preflight (msvcp140.dll >= 14.40) that turns a
    # silent 0xc0000005 crash at model load into an actionable startup warning.
    @unittest.skipUnless(sys.platform == "win32", "Windows-only runtime check")
    def test_native_runtime_status_shape(self):
        win_app = _load_windows_app()
        detail, warning = win_app.native_runtime_status()
        self.assertIsInstance(detail, str)
        self.assertTrue(warning is None or isinstance(warning, str))

    @unittest.skipUnless(sys.platform == "win32", "Windows-only runtime check")
    def test_old_runtime_produces_warning(self):
        from unittest import mock
        win_app = _load_windows_app()
        # 14.29 is the exact version from the 2026-07-06 field crash
        fake_info = {'FileVersionMS': (14 << 16) | 29, 'FileVersionLS': 0}
        with mock.patch('win32api.GetFileVersionInfo', return_value=fake_info):
            detail, warning = win_app.native_runtime_status()
        self.assertEqual(detail, "msvcp140.dll 14.29")
        self.assertIsNotNone(warning)
        self.assertIn("vc_redist", warning)


class ReleaseWorkflowTests(unittest.TestCase):
    def test_release_workflow_exists(self):
        self.assertTrue((ROOT / ".github" / "workflows" / "release.yml").exists())

    def test_release_workflow_triggers_on_tag(self):
        with open(ROOT / ".github" / "workflows" / "release.yml", encoding="utf-8") as f:
            content = f.read()
        self.assertIn("tags:", content)
        self.assertIn("v*", content)
        # This fork releases via GitHub only — the PyPI name belongs upstream,
        # so the workflow must NOT try to publish there.
        self.assertNotIn("pypa/gh-action-pypi-publish", content)
        self.assertIn("softprops/action-gh-release", content)
        # The exe must embed the locally-built wheel (never install from PyPI).
        self.assertIn("PYAPP_PROJECT_PATH", content)


class PyprojectOptionalDepsTests(unittest.TestCase):
    def test_noise_optional_dep(self):
        import tomllib
        with open(ROOT / "pyproject.toml", "rb") as f:
            data = tomllib.load(f)
        extras = data.get("project", {}).get("optional-dependencies", {})
        self.assertIn("noise", extras)
        self.assertTrue(any("noisereduce" in d for d in extras["noise"]))


class SelftestModuleTests(unittest.TestCase):
    def test_module_importable(self):
        from whisper_key import selftest
        self.assertTrue(hasattr(selftest, 'run_selftest'))

    def test_report_helper(self):
        import io
        import sys
        from whisper_key.selftest import _report
        failures = []
        old_stdout = sys.stdout
        sys.stdout = io.StringIO()
        try:
            _report(True, "looks good", failures, "fake")
            _report(False, ("uh oh", "fix-me"), failures, "fake-2")
        finally:
            sys.stdout = old_stdout
        self.assertEqual(len(failures), 1)
        self.assertEqual(failures[0][0], "fake-2")


class FirstRunTests(unittest.TestCase):
    def test_flag_file_lifecycle(self):
        import tempfile
        import unittest.mock as mock
        from whisper_key import first_run

        with tempfile.TemporaryDirectory() as tmpdir:
            with mock.patch('whisper_key.first_run.get_user_app_data_path', return_value=tmpdir):
                self.assertTrue(first_run.is_first_run())
                first_run.mark_first_run_complete()
                self.assertFalse(first_run.is_first_run())

    def test_show_welcome_module_importable(self):
        from whisper_key import first_run
        self.assertTrue(hasattr(first_run, 'show_welcome_window'))


class CheatSheetTests(unittest.TestCase):
    def test_module_importable(self):
        from whisper_key import cheat_sheet
        self.assertTrue(hasattr(cheat_sheet, 'show_cheat_sheet'))

    # Same as the history window: `--cheat-sheet` needs the window to run on
    # the calling thread until it is closed.
    def test_block_runs_the_window_before_returning(self):
        import unittest.mock as mock
        from whisper_key import cheat_sheet
        fake_tk = mock.MagicMock()
        fake_config = mock.MagicMock(config={})
        with mock.patch.dict(sys.modules, {'tkinter': fake_tk}):
            cheat_sheet.show_cheat_sheet(fake_config, block=True)
        fake_tk.Tk.return_value.mainloop.assert_called_once()
        self.assertIsNone(cheat_sheet._current_root)


class BundleLogsTests(unittest.TestCase):
    def test_redaction_replaces_usernames(self):
        from whisper_key.bundle_logs import _redact
        sample = "Path: C:\\Users\\rohit\\AppData\\Roaming and email me at test@example.com"
        red = _redact(sample)
        self.assertNotIn("rohit", red.lower())
        self.assertNotIn("test@example.com", red)
        self.assertIn("<USER>", red)
        self.assertIn("<EMAIL>", red)

    def test_redaction_macos_linux_paths(self):
        from whisper_key.bundle_logs import _redact
        self.assertIn("<USER>", _redact("/Users/alice/.whisperkey/"))
        self.assertIn("<USER>", _redact("/home/bob/log.txt"))

    def test_bundle_creates_zip(self):
        import io
        import sys
        import tempfile
        import unittest.mock as mock
        import zipfile
        from whisper_key import bundle_logs

        with tempfile.TemporaryDirectory() as appdata:
            with tempfile.TemporaryDirectory() as out:
                output = f"{out}/bundle.zip"
                old_stdout = sys.stdout
                sys.stdout = io.StringIO()
                try:
                    with mock.patch('whisper_key.bundle_logs.get_user_app_data_path', return_value=appdata), \
                         mock.patch('whisper_key.bundle_logs._capture_doctor', return_value='[doctor mocked]'):
                        rc = bundle_logs.bundle_logs(output)
                finally:
                    sys.stdout = old_stdout
                self.assertEqual(rc, 0)
                with zipfile.ZipFile(output) as zf:
                    names = zf.namelist()
                self.assertIn('about.txt', names)
                self.assertIn('doctor.txt', names)


class LocalServerTests(unittest.TestCase):
    def test_module_importable(self):
        from whisper_key import local_server
        self.assertTrue(hasattr(local_server, 'run_server'))
        self.assertEqual(local_server.DEFAULT_PORT, 7777)

    def test_decode_wav_fallback(self):
        import io
        import wave
        import numpy as np
        from whisper_key.local_server import _decode_wav_fallback

        with io.BytesIO() as buf:
            with wave.open(buf, 'wb') as wf:
                wf.setnchannels(1)
                wf.setsampwidth(2)
                wf.setframerate(16000)
                samples = (np.sin(2 * np.pi * 440 * np.arange(16000) / 16000) * 32767).astype(np.int16)
                wf.writeframes(samples.tobytes())
            wav_bytes = buf.getvalue()

        decoded = _decode_wav_fallback(wav_bytes)
        self.assertEqual(decoded.dtype, np.float32)
        self.assertEqual(len(decoded), 16000)
        self.assertGreater(float(np.max(np.abs(decoded))), 0.5)


class MainCliFlagsTests(unittest.TestCase):
    def test_main_registers_new_flags(self):
        main_src = (ROOT / "src" / "whisper_key" / "main.py").read_text(encoding="utf-8")
        for flag in ('--selftest', '--cheat-sheet', '--bundle-logs', '--serve'):
            self.assertIn(flag, main_src, f"main.py should register {flag}")


class TroubleshootingDocTests(unittest.TestCase):
    def test_docs_exist(self):
        self.assertTrue((ROOT / "docs" / "troubleshooting.md").exists())
        self.assertTrue((ROOT / "docs" / "faq.md").exists())


class VersionBumpTests(unittest.TestCase):
    def test_pyproject_version(self):
        import tomllib
        with open(ROOT / "pyproject.toml", "rb") as f:
            data = tomllib.load(f)
        version = data["project"]["version"]
        major, minor = version.split('.')[:2]
        self.assertGreaterEqual((int(major), int(minor)), (0, 10))

    def test_citation_matches_pyproject(self):
        import tomllib
        with open(ROOT / "pyproject.toml", "rb") as f:
            pyproject_version = tomllib.load(f)["project"]["version"]
        citation = (ROOT / "CITATION.cff").read_text(encoding="utf-8")
        self.assertIn(f"version: {pyproject_version}", citation,
                      "CITATION.cff version must match pyproject.toml")


class _FakeHandler:
    """Minimal stand-in for BaseHTTPRequestHandler for parser tests."""
    def __init__(self, body: bytes, boundary: str, content_length=None):
        import io
        self.headers = {
            'Content-Type': f'multipart/form-data; boundary={boundary}',
            'Content-Length': str(content_length if content_length is not None else len(body)),
        }
        self.rfile = io.BytesIO(body)


def _build_multipart(boundary: str, file_bytes: bytes) -> bytes:
    b = boundary.encode()
    return (
        b'--' + b + b'\r\n'
        b'Content-Disposition: form-data; name="file"; filename="a.wav"\r\n'
        b'Content-Type: application/octet-stream\r\n\r\n'
        + file_bytes + b'\r\n'
        b'--' + b + b'--\r\n'
    )


class LocalServerSecurityTests(unittest.TestCase):
    # SRV-1: binary audio ending in 0x2D ('-') must NOT be truncated.
    def test_parse_multipart_preserves_trailing_dashes(self):
        from whisper_key.local_server import _parse_multipart
        audio = b'\x00\x01\x02\x2d\x2d\x2d'  # ends in three dashes
        body = _build_multipart('BoUnDaRy123', audio)
        fields = _parse_multipart(_FakeHandler(body, 'BoUnDaRy123'))
        self.assertEqual(fields['file']['data'], audio)

    # SRV-2: oversized Content-Length is rejected before the body is read.
    def test_oversized_content_length_rejected(self):
        from whisper_key import local_server
        huge = local_server.MAX_UPLOAD_BYTES + 1
        handler = _FakeHandler(b'x', 'B', content_length=huge)
        with self.assertRaises(ValueError):
            local_server._parse_multipart(handler)

    # SEC #3: negative Content-Length must be rejected (read(-1) would drain socket).
    def test_negative_content_length_rejected(self):
        from whisper_key import local_server
        handler = _FakeHandler(b'x', 'B', content_length=-1)
        with self.assertRaises(ValueError):
            local_server._parse_multipart(handler)


class BundleRedactionTests(unittest.TestCase):
    # SEC #2: URL credentials + secret query params masked in ALL bundled files
    # (this is what protects doctor.txt, not just user_settings.yaml).
    def test_redact_masks_url_credentials_and_tokens(self):
        from whisper_key.bundle_logs import _redact
        out = _redact("Ollama post-edit: http://user:s3cret@ollama.host:11434 reachable")
        self.assertNotIn("s3cret", out)
        self.assertIn("<REDACTED>@", out)
        out2 = _redact("GET https://api.example.com/x?token=abc123&z=1")
        self.assertNotIn("abc123", out2)
        self.assertIn("<REDACTED>", out2)

    # PRIV-1: sensitive config fields are masked in user_settings.yaml.
    def test_redact_yaml_masks_sensitive_fields(self):
        from whisper_key.bundle_logs import _redact_yaml
        sample = (
            "whisper:\n"
            "  hotwords: [SecretName, CodeWord]\n"
            "  initial_prompt: my private context\n"
            "postprocess:\n"
            "  llm:\n"
            "    endpoint: http://user:pass@host:11434\n"
        )
        out = _redact_yaml(sample)
        self.assertNotIn('SecretName', out)
        self.assertNotIn('CodeWord', out)
        self.assertNotIn('private context', out)
        self.assertNotIn('user:pass', out)
        self.assertIn('<REDACTED>', out)

    def test_redact_yaml_masks_block_hotwords(self):
        from whisper_key.bundle_logs import _redact_yaml
        sample = "whisper:\n  hotwords:\n    - Alpha\n    - Bravo\n  model: tiny\n"
        out = _redact_yaml(sample)
        self.assertNotIn('Alpha', out)
        self.assertNotIn('Bravo', out)
        self.assertIn('model: tiny', out)  # non-sensitive keys untouched


class VoiceCommandQuotingTests(unittest.TestCase):
    # VC-1: clipboard content is shell-quoted when expanded into a run: command.
    def test_shell_safe_quotes_clipboard(self):
        try:
            from whisper_key.voice_commands import VoiceCommandManager
        except Exception:
            self.skipTest("voice_commands not importable on this platform")
        import shlex
        import unittest.mock as mock
        vc = VoiceCommandManager.__new__(VoiceCommandManager)
        with mock.patch('whisper_key.voice_commands.pyperclip.paste', return_value='; rm -rf ~'):
            safe = vc._expand_template('echo ${clipboard}', shell_safe=True)
            raw = vc._expand_template('echo ${clipboard}', shell_safe=False)
        self.assertEqual(safe, 'echo ' + shlex.quote('; rm -rf ~'))
        self.assertEqual(raw, 'echo ; rm -rf ~')


class AutostartTests(unittest.TestCase):
    def test_module_and_api(self):
        from whisper_key import autostart
        for fn in ('is_supported', 'is_enabled', 'enable', 'disable', 'toggle'):
            self.assertTrue(callable(getattr(autostart, fn, None)), f"missing {fn}")

    def test_is_supported_matches_platform(self):
        import sys
        from whisper_key import autostart
        self.assertEqual(autostart.is_supported(), sys.platform in ('win32', 'darwin'))

    def test_launch_command_nonempty(self):
        from whisper_key import autostart
        cmd = autostart._launch_command()
        self.assertIsInstance(cmd, list)
        self.assertTrue(cmd and cmd[0])

    def test_macos_plist_roundtrip(self):
        import tempfile
        import unittest.mock as mock
        from pathlib import Path
        from whisper_key import autostart
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / 'agent.plist'
            with mock.patch('whisper_key.autostart._mac_plist_path', return_value=p):
                self.assertFalse(autostart._mac_is_enabled())
                autostart._mac_enable()
                self.assertTrue(autostart._mac_is_enabled())
                content = p.read_text(encoding='utf-8')
                self.assertIn('RunAtLoad', content)
                self.assertIn('com.insightfulanalytics.whisper-local', content)
                autostart._mac_disable()
                self.assertFalse(autostart._mac_is_enabled())

    def test_main_registers_autostart_flags(self):
        main_src = (ROOT / "src" / "whisper_key" / "main.py").read_text(encoding="utf-8")
        self.assertIn('--enable-autostart', main_src)
        self.assertIn('--disable-autostart', main_src)


class DefaultsTests(unittest.TestCase):
    def test_default_model_and_recording_mode(self):
        from ruamel.yaml import YAML
        path = ROOT / "src" / "whisper_key" / "config.defaults.yaml"
        with open(path, encoding="utf-8") as f:
            cfg = YAML().load(f)
        self.assertEqual(cfg["whisper"]["model"], "base")
        self.assertEqual(cfg["hotkey"]["recording_mode"], "push_to_talk")

    def test_profiles_no_tiny_downgrade(self):
        from ruamel.yaml import YAML
        path = ROOT / "src" / "whisper_key" / "profiles.defaults.yaml"
        with open(path, encoding="utf-8") as f:
            data = YAML().load(f)
        for name, prof in data["profiles"].items():
            model = (prof.get("overrides", {}).get("whisper") or {}).get("model")
            self.assertNotEqual(model, "tiny", f"profile '{name}' still pins tiny")

    def test_export_covers_all_user_files(self):
        # backup/restore must include every user-editable config file.
        from whisper_key.settings_io import EXPORTABLE_FILES
        for f in ("user_settings.yaml", "commands.yaml", "profiles.yaml",
                  "app_rules.yaml", "transforms.yaml"):
            self.assertIn(f, EXPORTABLE_FILES)


class ReviewFixTests(unittest.TestCase):
    # update_check must not crash on a "-dev" suffixed local version.
    def test_is_newer_handles_dev_suffix(self):
        from whisper_key.update_check import _is_newer
        self.assertTrue(_is_newer("0.12.0", "0.11.0-dev"))
        self.assertFalse(_is_newer("0.11.0", "0.11.0-dev"))   # same core, not newer
        self.assertFalse(_is_newer("1.2", "1.2.0"))           # padded equal
        self.assertTrue(_is_newer("v1.3.0", "1.2.9"))         # leading v tolerated

    # settings_ui._coerce must keep free-text settings as strings even when numeric-looking.
    def test_coerce_is_type_aware(self):
        from whisper_key.settings_ui import _coerce
        sentinel = object()  # not a BooleanVar
        self.assertEqual(_coerce(sentinel, "2024", "whisper.initial_prompt"), "2024")
        self.assertEqual(_coerce(sentinel, "3", "postprocess.llm.model"), "3")
        self.assertEqual(_coerce(sentinel, "5", "whisper.beam_size"), 5)
        self.assertAlmostEqual(_coerce(sentinel, "0.75", "audio.noise_suppression.strength"), 0.75)

    # autostart.toggle returns the achieved state (macOS path, temp plist).
    def test_autostart_toggle_returns_state(self):
        import sys
        if sys.platform != "darwin":
            self.skipTest("toggle round-trip exercised via macOS plist path only")
        import tempfile, unittest.mock as mock
        from pathlib import Path
        from whisper_key import autostart
        with tempfile.TemporaryDirectory() as d:
            with mock.patch("whisper_key.autostart._mac_plist_path", return_value=Path(d) / "a.plist"):
                self.assertTrue(autostart.toggle())
                self.assertFalse(autostart.toggle())


class StreamingDeliveryDecisionTests(unittest.TestCase):
    def _cfg(self, on=True):
        return {'deliver_to_cursor': on}

    def test_off_by_default(self):
        from whisper_key.streaming_delivery import decide_stream_delivery
        self.assertFalse(decide_stream_delivery({}, True, True, True, None))

    def test_all_conditions_met(self):
        from whisper_key.streaming_delivery import decide_stream_delivery
        self.assertTrue(decide_stream_delivery(self._cfg(), True, True, True, None))

    def test_requires_streaming_available(self):
        from whisper_key.streaming_delivery import decide_stream_delivery
        self.assertFalse(decide_stream_delivery(self._cfg(), False, True, True, None))

    def test_requires_auto_paste(self):
        from whisper_key.streaming_delivery import decide_stream_delivery
        self.assertFalse(decide_stream_delivery(self._cfg(), True, False, True, None))

    def test_requires_textable_foreground(self):
        from whisper_key.streaming_delivery import decide_stream_delivery
        self.assertFalse(decide_stream_delivery(self._cfg(), True, True, False, None))

    def test_respects_app_rule_suppress_and_copyonly(self):
        from whisper_key.streaming_delivery import decide_stream_delivery
        self.assertFalse(decide_stream_delivery(self._cfg(), True, True, True, {'suppress': True}))
        self.assertFalse(decide_stream_delivery(self._cfg(), True, True, True, {'auto_paste': False}))
        # a rule that doesn't touch delivery is fine
        self.assertTrue(decide_stream_delivery(self._cfg(), True, True, True, {'initial_prompt': 'x'}))


class StreamingDeliveryWorkerTests(unittest.TestCase):
    def test_segments_delivered_in_order_and_recorded(self):
        from whisper_key.streaming_delivery import StreamingDelivery
        delivered = []
        sd = StreamingDelivery(deliver_fn=delivered.append)
        sd.start()
        sd.submit_final("hello")
        sd.submit_final("world")
        full = sd.stop()
        self.assertEqual(delivered, ["hello ", "world "])
        self.assertEqual(full, "hello world")
        self.assertTrue(sd.submitted_any)

    def test_blank_segments_ignored(self):
        from whisper_key.streaming_delivery import StreamingDelivery
        delivered = []
        sd = StreamingDelivery(deliver_fn=delivered.append)
        sd.start()
        sd.submit_final("   ")
        sd.submit_final("")
        self.assertEqual(sd.stop(), "")
        self.assertEqual(delivered, [])
        self.assertFalse(sd.submitted_any)

    def test_stop_is_idempotent(self):
        from whisper_key.streaming_delivery import StreamingDelivery
        sd = StreamingDelivery(deliver_fn=lambda s: None)
        sd.start()
        sd.submit_final("x")
        self.assertEqual(sd.stop(), "x")
        self.assertEqual(sd.stop(), "x")  # second stop returns same, no error

    def test_deliver_fn_exception_does_not_crash_and_flags_failure(self):
        from whisper_key.streaming_delivery import StreamingDelivery
        def boom(_):
            raise RuntimeError("boom")
        sd = StreamingDelivery(deliver_fn=boom)
        sd.start()
        sd.submit_final("x")
        # stop() must still return cleanly even though delivery raised
        self.assertEqual(sd.stop(), "")
        self.assertTrue(sd.had_failure)

    def test_no_failure_flag_on_clean_delivery(self):
        from whisper_key.streaming_delivery import StreamingDelivery
        sd = StreamingDelivery(deliver_fn=lambda s: None)
        sd.start()
        sd.submit_final("ok")
        sd.stop()
        self.assertFalse(sd.had_failure)

    def test_submit_after_stop_is_ignored(self):
        # Closes the submit/stop race: a late segment after stop is dropped, not enqueued.
        from whisper_key.streaming_delivery import StreamingDelivery
        delivered = []
        sd = StreamingDelivery(deliver_fn=delivered.append)
        sd.start()
        sd.submit_final("a")
        sd.stop()
        sd.submit_final("late")
        self.assertEqual(delivered, ["a "])


# --- Lean-import contract -------------------------------------------------
# CI installs a deliberately tight dependency set. This class is the guard that
# stops the "works on my machine, red on Windows/macOS CI" import regression from
# coming back; it had been patched away four times with one-off skipTest calls
# before the cause was traced to the platform package importing its backends eagerly.
class WindowGlowTests(unittest.TestCase):
    def test_flash_sends_its_state_then_ends(self):
        from whisper_key.window_glow import WindowGlow
        glow = WindowGlow(level_provider=lambda: 0.0)
        glow.flash_success()
        start = glow._flash_until - glow.SUCCESS_S
        self.assertEqual(glow._next_frame(start + 0.1), ('success', 0.0))
        self.assertIsNone(glow._next_frame(start + glow.SUCCESS_S + 0.1))

    def test_recording_level_rises_at_once_and_decays(self):
        from whisper_key.window_glow import WindowGlow
        levels = iter([0.04, 0.0])
        glow = WindowGlow(level_provider=lambda: next(levels))
        glow.show_recording()
        self.assertEqual(glow._next_frame(0.0), ('recording', 1.0))  # 0.04 x 25, clamped
        state, level = glow._next_frame(0.0)
        self.assertEqual(state, 'recording')
        self.assertAlmostEqual(level, glow.DECAY)

    def test_unavailable_without_a_compositor(self):
        from unittest import mock
        from whisper_key.window_glow import WindowGlow
        glow = WindowGlow(level_provider=lambda: 0.0)
        glow._backend = mock.Mock(is_supported=mock.Mock(return_value=False))
        self.assertFalse(glow.available)
        glow.start()
        self.assertIsNone(glow._thread)
        glow._backend.start.assert_not_called()

    def test_frames_reach_the_backend_and_shutdown_stops_it(self):
        import time
        from unittest import mock
        from whisper_key.window_glow import WindowGlow
        glow = WindowGlow(level_provider=lambda: 0.02)
        glow._backend = mock.Mock(is_supported=mock.Mock(return_value=True))
        glow.start()
        glow.show_recording()
        time.sleep(0.15)
        glow.shutdown()
        glow._backend.start.assert_called_once_with()
        state, level = glow._backend.show.call_args.args
        self.assertEqual(state, 'recording')
        self.assertGreater(level, 0.0)
        glow._backend.clear.assert_called()
        glow._backend.stop.assert_called_once_with()


class GlowShapeTests(unittest.TestCase):
    MONITORS = [
        {'id': 0, 'name': 'DP-1', 'x': 0, 'y': 0, 'width': 2560, 'height': 1440, 'scale': 1.0,
         'transform': 0, 'focused': False},
        {'id': 1, 'name': 'HDMI-A-1', 'x': 2560, 'y': 0, 'width': 3840, 'height': 2160, 'scale': 1.5,
         'transform': 0, 'focused': True},
    ]

    def test_commands_round_trip_and_reject_junk(self):
        from whisper_key.platform.linux.glow_shape import format_command, parse_command
        self.assertEqual(format_command('recording', 0.4234), 'recording 0.423\n')
        self.assertEqual(parse_command(format_command('recording', 2.0)), ('recording', 1.0))
        self.assertEqual(parse_command('hide'), ('hide', 0.0))
        self.assertIsNone(parse_command('explode 1'))
        self.assertIsNone(parse_command(''))

    def test_band_sits_on_the_window_bottom_in_monitor_coordinates(self):
        from whisper_key.platform.linux.glow_shape import Band, band_rect
        window = {'monitor': 1, 'at': [2600, 100], 'size': [1000, 1000]}
        self.assertEqual(band_rect(window, self.MONITORS), Band('HDMI-A-1', 40, 900, 1000, 200))

    def test_band_is_clipped_to_the_scaled_monitor(self):
        from whisper_key.platform.linux.glow_shape import band_rect
        window = {'monitor': 1, 'at': [4560, 800], 'size': [1200, 900]}  # runs off the right and bottom
        band = band_rect(window, self.MONITORS)
        self.assertEqual((band.left, band.width), (2000, 560))  # monitor is 2560x1440 logical
        self.assertEqual(band.top + band.height, 1440)

    def test_no_window_spans_the_focused_monitor(self):
        from whisper_key.platform.linux.glow_shape import band_rect
        band = band_rect({}, self.MONITORS)
        self.assertEqual(band, ('HDMI-A-1', 0, 1440 - 288, 2560, 288))  # a fifth of 1440 logical

    def test_band_height_is_clamped(self):
        from whisper_key.platform.linux.glow_shape import BAND_MAX, BAND_MIN, band_height
        self.assertEqual(band_height(300), BAND_MIN)
        self.assertEqual(band_height(5000), BAND_MAX)
        self.assertEqual(band_height(80), 80)  # never taller than the window

    def test_accent_comes_from_the_omarchy_theme(self):
        import tempfile
        from pathlib import Path
        from whisper_key.platform.linux.glow_shape import DEFAULT_ACCENT, theme_accent
        with tempfile.TemporaryDirectory() as home:
            environ = {'HOME': home}
            self.assertEqual(theme_accent(environ), DEFAULT_ACCENT)
            theme = Path(home, '.local', 'state', 'omarchy', 'current', 'theme')
            theme.mkdir(parents=True)
            (theme / 'colors.toml').write_text('accent = "#E68E0D"\n', encoding='utf-8')
            self.assertEqual(theme_accent(environ), '#e68e0d')
            (theme / 'colors.toml').write_text('accent = "orange"\n', encoding='utf-8')
            self.assertEqual(theme_accent(environ), DEFAULT_ACCENT)

    def test_louder_voice_draws_a_taller_glow(self):
        from whisper_key.platform.linux.glow_shape import Phases, glow_polygons
        phases = Phases(1.0, 2.0, 3.0)

        def top(level):
            return min(y for polygon in glow_polygons(1000, 200, level, phases) for _, y in polygon)

        self.assertLess(top(1.0), top(0.0))
        quiet = glow_polygons(1000, 200, 1.0, phases, calm=True)
        self.assertEqual(quiet, glow_polygons(1000, 200, 0.0, phases, calm=True))  # calm ignores level
        for polygon in glow_polygons(1000, 200, 1.0, phases, overscan=10):
            for x, y in polygon:
                self.assertTrue(-10 <= x <= 1010 and 0 <= y <= 210)

    # A level change alters how fast the waves flow, never where they are, so
    # a twitchy level can't make them jump.
    def test_waves_move_smoothly_whatever_the_level(self):
        from whisper_key.platform.linux.glow_shape import Phases, advance_phases
        start = Phases(1.0, 2.0, 3.0)
        self.assertEqual(advance_phases(start, 1.0, 0.0), start)
        quiet = advance_phases(start, 0.0, 1 / 60)
        loud = advance_phases(start, 1.0, 1 / 60)
        self.assertGreater(loud.long, quiet.long)
        self.assertLess(loud.long - start.long, 0.05)  # under 3 degrees a frame at full voice

    def test_room_noise_reads_as_silence(self):
        from whisper_key.platform.linux.glow_shape import REST_GATE, voice_level
        self.assertEqual(voice_level(REST_GATE * 0.9), 0.0)
        self.assertEqual(voice_level(1.0), 1.0)
        self.assertGreater(voice_level(0.5), 0.0)


@unittest.skipUnless(sys.platform.startswith('linux'), "the glow helper is a Linux process")
class GlowBackendTests(unittest.TestCase):
    def test_commands_reach_the_helper_and_stop_ends_it(self):
        import tempfile
        from pathlib import Path
        from unittest import mock
        from whisper_key.platform.linux import window_glow
        with tempfile.TemporaryDirectory() as folder:
            received = Path(folder, 'received.txt')
            stand_in = [sys.executable, '-c',
                        f'import sys; open({str(received)!r}, "w").write(sys.stdin.read())']
            with mock.patch.object(window_glow, '_helper_command', return_value=stand_in):
                window_glow.start()
                window_glow.show('recording', 0.5)
                window_glow.clear()
                window_glow.stop()
            self.assertEqual(received.read_text(), 'recording 0.500\nhide 0.000\n')
class RecordingIndicatorsTests(unittest.TestCase):
    def test_indicators_fan_out_and_skip_missing_methods(self):
        from unittest import mock
        from whisper_key.indicators import RecordingIndicators
        pill = mock.Mock()
        glow = mock.Mock(spec=['show_recording'])
        group = RecordingIndicators([pill, glow])
        self.assertTrue(group)
        self.assertFalse(RecordingIndicators([]))
        group.show_recording()
        group.set_position('top-left')
        pill.show_recording.assert_called_once_with()
        glow.show_recording.assert_called_once_with()
        pill.set_position.assert_called_once_with('top-left')

    def test_one_failing_indicator_does_not_stop_the_others(self):
        from unittest import mock
        from whisper_key.indicators import RecordingIndicators
        broken = mock.Mock()
        broken.hide.side_effect = RuntimeError("boom")
        working = mock.Mock()
        RecordingIndicators([broken, working]).hide()
        working.hide.assert_called_once_with()


class LeanImportContractTests(unittest.TestCase):

    # Out-of-process on purpose: by the time this runs, sys.modules in THIS
    # interpreter is already polluted by the rest of the suite, so an in-process
    # check would pass no matter how heavy the import got.
    def _modules_pulled_in_by(self, module_name, candidates):
        import json, subprocess
        probe = (f"import {module_name}, sys, json; "
                 f"print(json.dumps([m for m in {candidates!r} if m in sys.modules]))")
        result = subprocess.run([sys.executable, "-c", probe], cwd=ROOT / "src",
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    # config_manager wants one boolean (IS_MACOS). If importing it costs the whole
    # native stack, every lean environment breaks on a module nobody meant to load.
    def test_config_manager_does_not_import_platform_backends(self):
        heavy = ("global_hotkeys", "AppKit", "PIL", "pystray", "sounddevice", "faster_whisper")
        pulled = self._modules_pulled_in_by("whisper_key.config_manager", heavy)
        self.assertEqual(pulled, [], f"config_manager pulled in platform backends: {pulled}")

    # The package itself must stay free of its own backends until one is used.
    def test_platform_package_resolves_backends_lazily(self):
        heavy = ("global_hotkeys", "AppKit", "PIL", "pystray")
        pulled = self._modules_pulled_in_by("whisper_key.platform", heavy)
        self.assertEqual(pulled, [], f"platform package imported backends eagerly: {pulled}")


if __name__ == "__main__":
    unittest.main()
