# test_remote_transcription.py
# Covers remote transcription end to end: the client engine talking to a real
# local_server on loopback (auth, server identity proof, fields sent, fallback
# when the server is down) and the home-network address checks. Needs only
# numpy, so CI's lean job runs it.

import os
import sys
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from whisper_key import local_server, whisper_engine_remote  # noqa: E402
from whisper_key.whisper_engine_remote import (  # noqa: E402
    API_KEY_ENV, RemoteTranscriptionError, WhisperEngineRemote, is_private_address, require_private_host)

API_KEY = "test-key-123"
ONE_SECOND = np.full(16000, 0.1, dtype=np.float32)


# Stands in for WhisperEngine on both sides: records what it was asked to do
class FakeEngine:
    def __init__(self, reply="hello from the server"):
        self.reply = reply
        self.language = None
        self.initial_prompt = None
        self.task = 'transcribe'
        self.model_key = 'base'
        self.calls = []

    def transcribe_audio(self, audio_data):
        self.calls.append({'samples': len(audio_data), 'language': self.language,
                           'prompt': self.initial_prompt})
        return self.reply

    def change_model(self, key, progress_callback=None):
        self.model_key = key
        return True

    def is_loading(self):
        return False


# --- Home-network address checks ---------------------------------------------

def _fake_resolve(*addresses):
    return mock.patch.object(whisper_engine_remote.socket, 'getaddrinfo',
                             return_value=[(None, None, None, '', (a, 7777)) for a in addresses])


class PrivateAddressTests(unittest.TestCase):

    def test_recognises_home_network_addresses(self):
        for address in ('192.168.1.20', '10.0.0.5', '172.16.4.4', '127.0.0.1', 'fd00::1', 'fe80::1%3'):
            self.assertTrue(is_private_address(address), address)

    def test_rejects_public_and_garbage(self):
        for address in ('8.8.8.8', '1.1.1.1', '2606:4700::1111', 'homeserver'):
            self.assertFalse(is_private_address(address), address)

    def test_host_with_any_public_address_is_refused(self):
        with _fake_resolve('192.168.1.20', '1.1.1.1'):
            with self.assertRaises(RemoteTranscriptionError):
                require_private_host('homeserver', 7777)

    def test_private_host_is_accepted(self):
        with _fake_resolve('192.168.1.20'):
            self.assertEqual(require_private_host('homeserver', 7777), ['192.168.1.20'])


# --- Server-side guards -------------------------------------------------------

class ServerGuardTests(unittest.TestCase):

    def test_refuses_non_loopback_without_key(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop(API_KEY_ENV, None)
            with mock.patch.object(local_server, '_build_engine') as build:
                self.assertEqual(local_server.run_server('0.0.0.0', 0), 1)
                build.assert_not_called()

    def test_bearer_check(self):
        self.assertTrue(local_server._is_authorised({}, ''))
        self.assertFalse(local_server._is_authorised({}, API_KEY))
        self.assertFalse(local_server._is_authorised({'Authorization': 'Bearer nope'}, API_KEY))
        self.assertTrue(local_server._is_authorised({'Authorization': f'Bearer {API_KEY}'}, API_KEY))


# --- Client against a live loopback server -------------------------------------

class RemoteRoundTripTests(unittest.TestCase):

    def setUp(self):
        self.server_engine = FakeEngine()
        handler = local_server._make_handler(self.server_engine, API_KEY)
        self.httpd = ThreadingHTTPServer(('127.0.0.1', 0), handler)
        self.port = self.httpd.server_address[1]
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        env = mock.patch.dict(os.environ, {}, clear=False)
        env.start()
        os.environ.pop(API_KEY_ENV, None)
        self.addCleanup(env.stop)

    def tearDown(self):
        self.httpd.shutdown()
        self.httpd.server_close()

    def _client(self, api_key=API_KEY, local_engine=None, port=None):
        return WhisperEngineRemote(
            url=f'http://127.0.0.1:{port or self.port}', api_key=api_key,
            connect_timeout=1, timeout=5, local_engine=local_engine)

    def test_transcribes_remotely_and_sends_language_and_prompt(self):
        client = self._client()
        client.language = 'en'
        client.initial_prompt = 'Power BI, DAX'
        self.assertEqual(client.transcribe_audio(ONE_SECOND), 'hello from the server')
        call = self.server_engine.calls[0]
        self.assertEqual(call['samples'], 16000)
        self.assertEqual(call['language'], 'en')
        self.assertEqual(call['prompt'], 'Power BI, DAX')

    def test_wrong_key_falls_back_to_local(self):
        local = FakeEngine(reply='local text')
        client = self._client(api_key='wrong', local_engine=local)
        self.assertEqual(client.transcribe_audio(ONE_SECOND), 'local text')
        self.assertEqual(self.server_engine.calls, [])

    def test_unreachable_server_falls_back_then_skips_server(self):
        local = FakeEngine(reply='local text')
        client = self._client(local_engine=local, port=1)
        self.assertEqual(client.transcribe_audio(ONE_SECOND), 'local text')
        # Second recording inside retry_after goes straight to the local engine
        with mock.patch.object(client, '_transcribe_remotely') as remote:
            self.assertEqual(client.transcribe_audio(ONE_SECOND), 'local text')
            remote.assert_not_called()

    def test_no_fallback_returns_none(self):
        client = self._client(port=1)
        self.assertIsNone(client.transcribe_audio(ONE_SECOND))

    def test_impostor_server_gets_no_audio(self):
        # Same address, different machine: it cannot sign the nonce with our key
        impostor_engine = FakeEngine(reply='impostor')
        impostor = ThreadingHTTPServer(('127.0.0.1', 0), local_server._make_handler(impostor_engine, 'other-key'))
        threading.Thread(target=impostor.serve_forever, daemon=True).start()
        self.addCleanup(impostor.server_close)
        self.addCleanup(impostor.shutdown)
        local = FakeEngine(reply='local text')
        client = self._client(local_engine=local, port=impostor.server_address[1])
        self.assertEqual(client.transcribe_audio(ONE_SECOND), 'local text')
        self.assertEqual(impostor_engine.calls, [])

    def test_public_server_address_is_refused(self):
        local = FakeEngine(reply='local text')
        client = self._client(local_engine=local)
        with _fake_resolve('8.8.8.8'):
            self.assertEqual(client.transcribe_audio(ONE_SECOND), 'local text')
        self.assertEqual(self.server_engine.calls, [])

    def test_missing_key_is_a_config_error(self):
        with self.assertRaises(ValueError):
            self._client(api_key='')

    def test_runtime_settings_mirror_to_local_engine(self):
        local = FakeEngine()
        client = self._client(local_engine=local)
        client.language = 'fr'
        client.task = 'translate'
        self.assertEqual((local.language, local.task), ('fr', 'translate'))
        self.assertEqual(client.model_key, 'base')


if __name__ == '__main__':
    unittest.main()
