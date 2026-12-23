# test_microphone_choice.py
# Checks how a microphone choice is saved and carried out: old device numbers in
# the config are refused, and a tray click survives PortAudio renumbering.
# Needs the app's own dependencies, so CI's lean smoke job does not run it.

import logging
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

try:
    from whisper_key import audio_devices, config_manager, state_manager, system_tray
except ImportError:  # audio or tray dependencies missing: nothing to test against
    state_manager = None


@unittest.skipIf(state_manager is None, "app dependencies not installed")
class MicrophoneChoiceTests(unittest.TestCase):

    def make_state_manager(self, current_names):
        def query_devices(index=None):
            devices = [{'name': name, 'hostapi': 0, 'max_input_channels': 1} for name in current_names]
            return devices if index is None else devices[index]

        fake_sd = mock.Mock(query_devices=query_devices,
                            query_hostapis=lambda: [{'name': 'Windows WASAPI'}])
        for module in (audio_devices, state_manager):
            patch = mock.patch.object(module, 'sd', fake_sd)
            patch.start()
            self.addCleanup(patch.stop)

        manager = state_manager.StateManager.__new__(state_manager.StateManager)
        manager.logger = logging.getLogger("test")
        manager._current_audio_host = 'Windows WASAPI'
        manager.audio_recorder = mock.Mock(device=0)
        manager.get_current_state = lambda: "idle"
        manager._execute_audio_device_change = mock.Mock(return_value=True)
        return manager

    def test_stale_menu_number_is_looked_up_by_name(self):
        manager = self.make_state_manager(["Array", "Speakers [Loopback]", "Webcam"])
        self.assertTrue(manager.request_audio_device_change(1, "Webcam"))
        manager._execute_audio_device_change.assert_called_once_with(2, "Webcam")

    def test_unplugged_microphone_is_refused(self):
        manager = self.make_state_manager(["Array"])
        self.assertFalse(manager.request_audio_device_change(1, "Webcam"))
        manager._execute_audio_device_change.assert_not_called()

    def test_picking_the_microphone_in_use_makes_it_the_choice(self):
        manager = self.make_state_manager(["Array", "Webcam"])
        self.assertTrue(manager.request_audio_device_change(0, "Array"))
        manager.audio_recorder.prefer_current_device.assert_called_once_with()

    def test_tray_saves_the_name(self):
        tray = mock.Mock()
        tray.state_manager.request_audio_device_change.return_value = True
        system_tray.SystemTray._select_audio_device(tray, 2, "Webcam")
        tray.config_manager.update_user_setting.assert_called_once_with('audio', 'input_device', "Webcam")

    def test_config_refuses_device_numbers_and_keeps_names(self):
        defaults = config_manager.ConfigManager(use_user_settings=False, quiet=True)._load_default_config()
        for saved, expected in ((20, "default"), ("Webcam", "Webcam")):
            config = config_manager.deep_merge_config(defaults, {'audio': {'input_device': saved}})
            validated = config_manager.validate_config(config, defaults, logging.getLogger("test"))
            self.assertEqual(validated['audio']['input_device'], expected)


if __name__ == "__main__":
    unittest.main()
