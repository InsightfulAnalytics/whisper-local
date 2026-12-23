# hotkey_listener.py
# Registers global hotkeys and maps them to StateManager actions: record (toggle
# or push-to-talk), stop, auto-send, cancel, command mode, AI rephrase, pause-all,
# and per-transform hotkeys. Handles PTT press/release and re-registration when
# transforms or hotkey config change. Backed by the platform.hotkeys layer.

import logging
import threading

from .platform import IS_MACOS, hotkeys
from .state_manager import StateManager

class HotkeyListener:
    def __init__(self, state_manager: StateManager, recording_hotkey: str, stop_key: str,
                 auto_send_key: str = None, cancel_combination: str = None,
                 command_hotkey: str = None, rephrase_hotkey: str = None,
                 pause_hotkey: str = None, transforms_manager=None,
                 recording_mode: str = "push_to_talk"):
        self.state_manager = state_manager
        self.recording_hotkey = recording_hotkey
        self.stop_key = stop_key
        self.auto_send_key = auto_send_key
        self.cancel_combination = cancel_combination
        self.command_hotkey = command_hotkey
        self.rephrase_hotkey = rephrase_hotkey
        self.pause_hotkey = pause_hotkey
        self.transforms_manager = transforms_manager
        self.recording_mode = recording_mode
        self.keys_armed = True
        self.is_listening = False
        self.is_paused = False
        # Guards quick-tap rephrase presses where release arrives during the
        # 120 ms clipboard copy sleep inside start_rephrase_recording().
        self._rephrase_lock = threading.Lock()
        self._rephrase_starting = False
        self._rephrase_release_pending = False
        self.logger = logging.getLogger(__name__)

        self._setup_hotkeys()

        self.start_listening()

    def _setup_hotkeys(self):
        hotkey_configs = []

        if self.recording_mode == "push_to_talk":
            hotkey_configs.append({
                'combination': self.recording_hotkey,
                'callback': self._standard_hotkey_pressed,
                'release_callback': self._push_to_talk_released,
                'name': 'standard (push-to-talk)'
            })
        else:
            hotkey_configs.append({
                'combination': self.recording_hotkey,
                'callback': self._standard_hotkey_pressed,
                'release_callback': self._arm_keys_on_release,
                'name': 'standard'
            })

        hotkey_configs.append({
            'combination': self.stop_key,
            'callback': self._stop_key_pressed,
            'release_callback': self._arm_keys_on_release,
            'name': 'stop'
        })

        if self.auto_send_key:
            hotkey_configs.append({
                'combination': self.auto_send_key,
                'callback': self._auto_send_key_pressed,
                'release_callback': self._arm_keys_on_release,
                'name': 'auto-send'
            })

        if self.cancel_combination:
            hotkey_configs.append({
                'combination': self.cancel_combination,
                'callback': self._cancel_hotkey_pressed,
                'name': 'cancel'
            })

        if self.command_hotkey:
            if self.recording_mode == "push_to_talk":
                hotkey_configs.append({
                    'combination': self.command_hotkey,
                    'callback': self._command_hotkey_pressed,
                    'release_callback': self._push_to_talk_released,
                    'name': 'command (push-to-talk)'
                })
            else:
                hotkey_configs.append({
                    'combination': self.command_hotkey,
                    'callback': self._command_hotkey_pressed,
                    'name': 'command'
                })

        if self.rephrase_hotkey:
            hotkey_configs.append({
                'combination': self.rephrase_hotkey,
                'callback': self._rephrase_hotkey_pressed,
                'release_callback': self._rephrase_hotkey_released,
                'name': 'rephrase (push-to-talk)'
            })

        if self.pause_hotkey:
            hotkey_configs.append({
                'combination': self.pause_hotkey,
                'callback': self._pause_hotkey_pressed,
                'name': 'pause'
            })

        if self.transforms_manager:
            def make_transform_callback(transform_name):
                return lambda: self.state_manager.apply_transform(transform_name)
            for transform in self.transforms_manager.transforms_with_hotkeys():
                hotkey_configs.append({
                    'combination': transform['hotkey'],
                    'callback': make_transform_callback(transform.get('name', '?')),
                    'name': f"transform:{transform.get('name', '?')}"
                })

        hotkey_configs.sort(key=self._get_hotkey_combination_specificity, reverse=True)

        self.hotkey_bindings = []
        for config in hotkey_configs:
            hotkey = config['combination'].lower().strip()
            self.hotkey_bindings.append([
                hotkey,
                config['callback'],
                config.get('release_callback') or None,
                False
            ])
            self.logger.info(f"Configured {config['name']} hotkey: {hotkey}")

        self.logger.info(f"Total hotkeys configured: {len(self.hotkey_bindings)}")

    def _get_hotkey_combination_specificity(self, hotkey_config: dict) -> int:
        combination = hotkey_config['combination'].lower()
        return len(combination.split('+'))

    def _standard_hotkey_pressed(self):
        self.logger.info(f"Standard hotkey pressed: {self.recording_hotkey}")
        self.keys_armed = False
        self.state_manager.start_recording()

    def _push_to_talk_released(self):
        self.logger.info("Push-to-talk key released")
        self.keys_armed = True
        self.state_manager.stop_recording()

    def _stop_key_pressed(self):
        self.logger.debug(f"Stop key pressed: {self.stop_key}, keys_armed={self.keys_armed}")

        if self.keys_armed:
            self.logger.info(f"Stop key activated: {self.stop_key}")
            self.state_manager.stop_recording()
        else:
            self.logger.debug("Stop key ignored - waiting for key release first")

    def _auto_send_key_pressed(self):
        self.logger.debug(f"Auto-send key pressed: {self.auto_send_key}, keys_armed={self.keys_armed}")

        if not self.state_manager.audio_recorder.get_recording_status():
            self.logger.debug("Auto-send key ignored - not currently recording")
            return

        if not self.keys_armed:
            self.logger.debug("Auto-send key ignored - waiting for key release first")
            return

        self.keys_armed = False

        self.state_manager.stop_recording(use_auto_enter=True)

    def _cancel_hotkey_pressed(self):
        self.logger.info(f"Cancel hotkey pressed: {self.cancel_combination}")
        self.state_manager.cancel_recording_hotkey_pressed()

    def _command_hotkey_pressed(self):
        self.logger.info(f"Command hotkey pressed: {self.command_hotkey}")
        self.keys_armed = False
        self.state_manager.start_command_recording()

    def _rephrase_hotkey_pressed(self):
        self.logger.info(f"Rephrase hotkey pressed: {self.rephrase_hotkey}")
        self.keys_armed = False
        with self._rephrase_lock:
            self._rephrase_starting = True
            self._rephrase_release_pending = False
        try:
            self.state_manager.start_rephrase_recording()
        finally:
            with self._rephrase_lock:
                self._rephrase_starting = False
                should_stop = self._rephrase_release_pending
                self._rephrase_release_pending = False
            if should_stop:
                self.logger.info("Rephrase key was released during startup copy; stopping recording")
                self.state_manager.stop_recording()

    def _rephrase_hotkey_released(self):
        self.logger.info("Rephrase hotkey released")
        self.keys_armed = True
        with self._rephrase_lock:
            if self._rephrase_starting:
                self._rephrase_release_pending = True
                return
        self.state_manager.stop_recording()

    # Runs NSEvent monitor registration/teardown on the main thread on macOS,
    # since AppKit requires monitor mutations on the main run loop.
    def _run_on_hotkey_thread(self, fn):
        if IS_MACOS and threading.current_thread() is not threading.main_thread():
            try:
                from PyObjCTools import AppHelper
            except ImportError:
                self.logger.debug("PyObjCTools.AppHelper unavailable; invoking hotkey update on current thread")
                fn()
                return
            done = threading.Event()
            error_holder = []

            def wrapper():
                try:
                    fn()
                except Exception as exc:
                    error_holder.append(exc)
                finally:
                    done.set()

            AppHelper.callAfter(wrapper)
            done.wait(timeout=2.0)
            if error_holder:
                raise error_holder[0]
            return
        fn()

    # Re-registers either only the pause hotkey (when paused) or all bindings.
    def _reregister_active_bindings(self):
        if self.is_paused:
            pause_key = (self.pause_hotkey or '').lower().strip()
            bindings = [b for b in self.hotkey_bindings if pause_key and b[0] == pause_key]
        else:
            bindings = self.hotkey_bindings

        def apply():
            hotkeys.stop()
            if bindings:
                hotkeys.register(bindings)
                hotkeys.start()

        self._run_on_hotkey_thread(apply)

    def _pause_hotkey_pressed(self):
        self.is_paused = not self.is_paused
        if self.is_paused:
            self.logger.info("Hotkeys paused")
            print("\n⏸  Whisper Local hotkeys PAUSED. Press again to resume.")
            self.state_manager.set_paused(True)
            try:
                self._reregister_active_bindings()
            except Exception as e:
                self.logger.error(f"Failed to reduce to pause-only: {e}")
        else:
            self.logger.info("Hotkeys resumed")
            print("\n▶  Whisper Local hotkeys RESUMED.")
            self.state_manager.set_paused(False)
            try:
                self._reregister_active_bindings()
            except Exception as e:
                self.logger.error(f"Failed to restore hotkeys: {e}")

    def _arm_keys_on_release(self):
        self.logger.debug("Key released - arming stop/auto-send keys")
        self.keys_armed = True

    def start_listening(self):
        if self.is_listening:
            return

        try:
            def do_start():
                if self.is_paused:
                    pause_key = (self.pause_hotkey or '').lower().strip()
                    bindings = [b for b in self.hotkey_bindings if pause_key and b[0] == pause_key]
                    if bindings:
                        hotkeys.register(bindings)
                        hotkeys.start()
                else:
                    hotkeys.register(self.hotkey_bindings)
                    hotkeys.start()

            self._run_on_hotkey_thread(do_start)
            self.is_listening = True

        except Exception as e:
            self.logger.error(f"Failed to start hotkey listener: {e}")
            raise

    def stop_listening(self):
        if not self.is_listening:
            return

        try:
            self._run_on_hotkey_thread(hotkeys.stop)
            self.is_listening = False
            self.logger.info("Hotkey listener stopped")

        except Exception as e:
            self.logger.error(f"Error stopping hotkey listener: {e}")

    def change_hotkey_config(self, setting: str, value):
        valid_settings = ['recording_hotkey', 'stop_key', 'auto_send_key', 'cancel_combination', 'command_hotkey', 'rephrase_hotkey', 'pause_hotkey', 'recording_mode']

        if setting not in valid_settings:
            raise ValueError(f"Invalid setting '{setting}'. Valid options: {valid_settings}")

        old_value = getattr(self, setting)

        if old_value == value:
            return

        setattr(self, setting, value)
        self.logger.info(f"Changed {setting}: {old_value} -> {value}")

        self._setup_hotkeys()
        if self.is_listening:
            self._reregister_active_bindings()

    def is_active(self) -> bool:
        return self.is_listening

    def refresh_transforms(self):
        if not self.transforms_manager:
            return
        self.transforms_manager.reload_if_changed()
        self.logger.info("Re-registering hotkeys to pick up transform changes")
        try:
            self._setup_hotkeys()
            if self.is_listening:
                self._reregister_active_bindings()
        except Exception as e:
            self.logger.error(f"Failed to refresh transform hotkeys: {e}")
