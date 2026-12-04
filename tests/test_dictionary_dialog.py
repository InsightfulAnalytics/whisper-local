# test_dictionary_dialog.py
# The tray's add-word dialog must run in its own process: the running app
# already owns a Tk interpreter (the level pill), and a second one on another
# thread never delivered the Add button or Return key to Python.

import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))


class AddWordDialogLaunchTests(unittest.TestCase):
    def setUp(self):
        from whisper_key import dictionary
        self.dictionary = dictionary
        dictionary._dialog_process = None

    # The tray path starts the dialog module as a separate Python process.
    def test_opens_dialog_in_its_own_process(self):
        with mock.patch('subprocess.Popen') as popen:
            self.dictionary.open_add_word_dialog()
        command = popen.call_args.args[0]
        self.assertEqual(command[-2:], ['-m', 'whisper_key.dictionary'])

    # A second tray click while the dialog is open must not stack another one.
    def test_second_open_while_running_is_ignored(self):
        with mock.patch('subprocess.Popen') as popen:
            popen.return_value.poll.return_value = None
            self.dictionary.open_add_word_dialog()
            self.dictionary.open_add_word_dialog()
        self.assertEqual(popen.call_count, 1)

    # Once the dialog has closed, the next click opens a fresh one.
    def test_reopens_after_dialog_closed(self):
        with mock.patch('subprocess.Popen') as popen:
            popen.return_value.poll.return_value = 0
            self.dictionary.open_add_word_dialog()
            self.dictionary.open_add_word_dialog()
        self.assertEqual(popen.call_count, 2)


if __name__ == '__main__':
    unittest.main()
