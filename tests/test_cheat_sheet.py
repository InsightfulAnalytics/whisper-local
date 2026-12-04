# test_cheat_sheet.py
# On Linux the cheat sheet lists Hyprland's dictation bindings, not the app's
# own hotkey settings (which Linux never binds). These cover turning
# Hyprland's JSON binding list into rows.

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

# Hyprland's modifier bits
CTRL, ALT = 4, 8


def bind(key, modmask=0, description='', release=False):
    return {'key': key, 'modmask': modmask, 'description': description, 'release': release}


class HyprlandRowsTests(unittest.TestCase):
    def rows(self, binds):
        from whisper_key.cheat_sheet import hyprland_rows
        return hyprland_rows(binds)

    # Omarchy's and Whisper Local's own bindings, as `hyprctl binds -j` reports them.
    def test_omarchy_and_whisper_local_bindings(self):
        rows = self.rows([
            bind('XF86AudioRaiseVolume', description='Volume up'),
            bind('SPACE', ALT, 'Toggle dictation'),
            bind('Alt_R', ALT, 'Start dictation (push-to-talk)'),
            bind('Alt_R', ALT, 'Stop dictation (push-to-talk)', release=True),
            bind('SPACE', CTRL | ALT, 'Whisper Local: toggle dictation'),
            bind('Escape', 0, 'Whisper Local: cancel dictation'),
        ])
        self.assertEqual([(label, key) for label, key, _ in rows], [
            ('Toggle dictation', 'Alt+Space'),
            ('Push to talk', 'Hold Right Alt'),
            ('Toggle dictation', 'Ctrl+Alt+Space'),
            ('Cancel dictation', 'Esc'),
        ])

    # A key with no modifiers and no special name passes through as is.
    def test_plain_key(self):
        rows = self.rows([bind('F9', 0, 'Toggle dictation')])
        self.assertEqual(rows[0][1], 'F9')

    def test_no_dictation_bindings(self):
        self.assertEqual(self.rows([bind('Q', 64, 'Close window')]), [])


if __name__ == '__main__':
    unittest.main()
