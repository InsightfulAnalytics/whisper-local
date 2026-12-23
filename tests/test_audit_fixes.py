# test_audit_fixes.py
# Regression tests for the High-severity bugs fixed during the full-repo code
# review (redaction, Lua escaping, confirmation fail-closed, multipart parsing,
# streaming delivery failures, Unicode polish guard, Ollama validation, PID
# safety, safe atomic YAML IO, and stereo downmix).

import io
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from whisper_key import autostart, bundle_logs, instance_manager, safe_io  # noqa: E402
from whisper_key.platform.linux import keyboard as linux_keyboard  # noqa: E402
from whisper_key.streaming_delivery import StreamingDelivery  # noqa: E402


class SafeIOTests(unittest.TestCase):

    def test_atomic_write_text_and_mode_preservation(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "nested" / "config.yaml"
            safe_io.atomic_write_text(path, "a: 1\n", mode=0o600)
            self.assertEqual(path.read_text(encoding="utf-8"), "a: 1\n")
            safe_io.atomic_write_text(path, "a: 2\n")
            self.assertEqual(path.read_text(encoding="utf-8"), "a: 2\n")
            if os.name != "nt":
                self.assertEqual(path.stat().st_mode & 0o777, 0o600)

    def test_locked_update_yaml_preserves_comments_and_other_keys(self):
        try:
            from ruamel.yaml import YAML  # noqa: F401
        except ImportError:
            self.skipTest("ruamel.yaml not installed")

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "user_settings.yaml"
            path.write_text("# user comment\nwhisper:\n  hotwords:\n    - qwen\n", encoding="utf-8")

            def mutate(data):
                data["whisper"]["model"] = "small"

            safe_io.locked_update_yaml(path, mutate)
            content = path.read_text(encoding="utf-8")
            self.assertIn("# user comment", content)
            self.assertIn("qwen", content)
            self.assertIn("small", content)

    def test_downmix_to_mono_averages_stereo(self):
        try:
            import numpy as np
        except ImportError:
            self.skipTest("numpy not installed")

        stereo = np.array([[1.0, 3.0], [2.0, 6.0]], dtype=np.float32)
        mono = safe_io.downmix_to_mono(stereo)
        self.assertEqual(mono.shape, (2,))
        np.testing.assert_allclose(mono, [2.0, 4.0])

        stereo_i16 = np.array([[1000, 3000], [-2000, 2000]], dtype=np.int16)
        mono_i16 = safe_io.downmix_to_mono(stereo_i16)
        self.assertEqual(mono_i16.dtype, np.int16)
        np.testing.assert_array_equal(mono_i16, np.array([2000, 0], dtype=np.int16))

    def test_file_lock_is_reentrant_on_same_thread(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "settings.yaml"
            with safe_io.file_lock(path):
                with safe_io.file_lock(path):
                    safe_io.atomic_write_text(path, "ok: true\n")
            self.assertEqual(path.read_text(encoding="utf-8"), "ok: true\n")


class BundleRedactionRegressionTests(unittest.TestCase):

    def test_redacts_remote_api_key_and_bearer_tokens(self):
        yaml_text = (
            "whisper:\n"
            "  remote:\n"
            "    api_key: \"super-secret-remote-key\"\n"
            "postprocess:\n"
            "  llm:\n"
            "    claude_api_key: sk-ant-api03-1234567890abcdef\n"
        )
        redacted = bundle_logs._redact(bundle_logs._redact_yaml(yaml_text))
        self.assertNotIn("super-secret-remote-key", redacted)
        self.assertNotIn("sk-ant-api03-1234567890abcdef", redacted)

        log_line = "Authorization: Bearer abcdef1234567890\nWHISPER_LOCAL_API_KEY=my-secret-value\n"
        redacted_log = bundle_logs._redact(log_line)
        self.assertNotIn("abcdef1234567890", redacted_log)
        self.assertNotIn("my-secret-value", redacted_log)

    def test_rotated_log_sort_keeps_dot_1_before_dot_10(self):
        files = [Path("app.log.10"), Path("app.log.2"), Path("app.log.1")]
        ordered = sorted(files, key=bundle_logs._rotated_log_sort_key)
        self.assertEqual([p.name for p in ordered], ["app.log.1", "app.log.2", "app.log.10"])

    def test_redact_yaml_multiline_escaped_quote_and_bracket(self):
        yaml_text = (
            'whisper:\n'
            '  hotwords: [\n'
            '    "foo]bar",\n'
            '    "secretword"\n'
            '  ]\n'
            'postprocess:\n'
            '  llm:\n'
            '    claude_api_key: "part1\\"\n'
            '      part2secret" # it\'s fine\n'
            '    claude_model: claude-haiku-4-5\n'
        )
        redacted = bundle_logs._redact_yaml(yaml_text)
        self.assertNotIn("secretword", redacted)
        self.assertNotIn("part2secret", redacted)
        self.assertIn("claude-haiku-4-5", redacted)


class LinuxKeyboardSecurityTests(unittest.TestCase):

    def test_chord_lua_rejects_injection(self):
        self.assertIn('"v"', linux_keyboard._chord_lua("hl.MOD.CTRL", "v"))
        for bad in ('v") os.execute("id") --', "a\\b", "space bar", ""):
            with self.assertRaises(ValueError):
                linux_keyboard._chord_lua("hl.MOD.CTRL", bad)


class MacOSHotkeyParsingTests(unittest.TestCase):

    def test_rejects_unknown_or_windows_modifiers(self):
        fake_appkit = mock.MagicMock()
        fake_quartz = mock.MagicMock()
        with mock.patch.dict(sys.modules, {"AppKit": fake_appkit, "Quartz": fake_quartz}):
            sys.modules.pop("whisper_key.platform.macos.hotkeys", None)
            from whisper_key.platform.macos import hotkeys as mac_hotkeys
            self.assertIsNone(mac_hotkeys._parse_hotkey_string("win+space"))
            self.assertIsNone(mac_hotkeys._parse_hotkey_string("ctrl+unknownkey"))
            self.assertIsNone(mac_hotkeys._parse_hotkey_string(""))
            self.assertIsNotNone(mac_hotkeys._parse_hotkey_string("ctrl+option"))


class VoiceCommandSecurityTests(unittest.TestCase):

    def test_confirm_risky_command_fails_closed_without_dialog(self):
        try:
            from whisper_key.voice_commands import VoiceCommandManager
        except ImportError:
            self.skipTest("voice_commands deps not installed")

        mgr = VoiceCommandManager(enabled=False)
        with mock.patch("os.name", "posix"), \
             mock.patch("shutil.which", return_value=None), \
             mock.patch("subprocess.run", side_effect=OSError("no display")):
            self.assertFalse(mgr._confirm_risky_command("danger", "rm -rf /tmp/x"))

    def test_template_expansion_is_single_pass(self):
        try:
            from whisper_key.voice_commands import VoiceCommandManager
        except ImportError:
            self.skipTest("voice_commands deps not installed")

        mgr = VoiceCommandManager(enabled=False)
        with mock.patch.object(mgr, "_capture_selection", return_value=("${clipboard}", True)):
            with mock.patch("pyperclip.paste", return_value="SECRET"):
                expanded = mgr._expand_template("echo ${selection}")
                self.assertEqual(expanded, "echo ${clipboard}")
                self.assertNotIn("SECRET", expanded)


class LocalServerMultipartTests(unittest.TestCase):

    def test_multipart_preserves_trailing_crlf_in_binary_payload(self):
        from whisper_key import local_server

        boundary = b"----testboundary"
        payload = b"RIFF\x00\x00\x00\x00WAVEdata\r\n\r\n"
        body = (
            b"--" + boundary + b"\r\n"
            b'Content-Disposition: form-data; name="file"; filename="audio.wav"\r\n'
            b"Content-Type: audio/wav\r\n\r\n"
            + payload + b"\r\n"
            b"--" + boundary + b"--\r\n"
        )

        class FakeHandler:
            headers = {
                "Content-Type": f"multipart/form-data; boundary={boundary.decode()}",
                "Content-Length": str(len(body)),
            }
            rfile = io.BytesIO(body)

        fields = local_server._parse_multipart(FakeHandler())
        self.assertEqual(fields["file"]["data"], payload)


class StreamingDeliveryRegressionTests(unittest.TestCase):

    def test_false_return_marks_failure_and_skips_delivered_text(self):
        delivery = StreamingDelivery(deliver_fn=lambda text: False)
        delivery.start()
        delivery.submit_final("hello world")
        delivered = delivery.stop()
        self.assertTrue(delivery.had_failure)
        self.assertEqual(delivered, "")


class TextPostprocessRegressionTests(unittest.TestCase):

    def test_unicode_guard_detects_cjk_and_cyrillic_deletions(self):
        from whisper_key import text_postprocess
        self.assertFalse(text_postprocess._polish_is_safe("你好世界", ""))
        self.assertFalse(text_postprocess._polish_is_safe("Привет мир", "Привет"))
        self.assertTrue(text_postprocess._polish_is_safe("Привет мир", "Привет, мир!"))

    def test_normalize_ollama_endpoint_handles_schemeless(self):
        from whisper_key import text_postprocess
        self.assertEqual(
            text_postprocess._normalize_ollama_endpoint("127.0.0.1:11434/api/generate"),
            "http://127.0.0.1:11434/api/generate",
        )
        with self.assertRaises(ValueError):
            text_postprocess._post_json("ftp://example.com/api", {}, connect_timeout=1, read_timeout=1)


class InstanceManagerAndAutostartTests(unittest.TestCase):

    def test_terminate_rejects_non_positive_and_self_pid(self):
        with mock.patch("os.kill") as kill_mock:
            self.assertFalse(instance_manager._terminate(0))
            self.assertFalse(instance_manager._terminate(-1))
            self.assertFalse(instance_manager._terminate(os.getpid()))
            kill_mock.assert_not_called()

    def test_autostart_prefers_existing_pyapp(self):
        with tempfile.NamedTemporaryFile(delete=False) as tf:
            pyapp_path = tf.name
        try:
            with mock.patch.dict(os.environ, {"PYAPP": pyapp_path}):
                self.assertEqual(autostart._launch_command(), [pyapp_path])
        finally:
            os.unlink(pyapp_path)


if __name__ == "__main__":
    unittest.main()
