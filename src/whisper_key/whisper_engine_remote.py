# whisper_engine_remote.py
# Sends each recording to a whisper-local server (`whisper-local --serve`) on a
# home machine over Tailscale, and falls back to the local engine when the server
# cannot be reached. Mirrors WhisperEngine's public API so state_manager does not
# care which engine it holds. Enabled via whisper.remote.enabled.

import http.client
import io
import json
import logging
import os
import time
import uuid
import wave
from typing import Callable, Optional
from urllib.parse import urlsplit

import numpy as np

from . import tailscale

API_KEY_ENV = 'WHISPER_LOCAL_API_KEY'
SAMPLE_RATE = 16000


class RemoteTranscriptionError(Exception):
    pass


class WhisperEngineRemote:

    # ---------------------------------------------------------------------
    # Setup
    # ---------------------------------------------------------------------

    def __init__(self,
                 url: str,
                 api_key: str = '',
                 require_tailscale: bool = True,
                 connect_timeout: float = 2.0,
                 timeout: float = 30.0,
                 retry_after: float = 60.0,
                 local_engine=None,
                 language: Optional[str] = None,
                 initial_prompt: str = '',
                 task: str = 'transcribe',
                 vad_manager=None,
                 log_transcriptions: bool = False):
        parts = urlsplit(url)
        if parts.scheme not in ('http', 'https') or not parts.hostname:
            raise ValueError(f"whisper.remote.url must look like http://host:7777, got '{url}'")

        self.url = url
        self.scheme = parts.scheme
        self.host = parts.hostname
        self.port = parts.port or (443 if parts.scheme == 'https' else 80)
        self.path = parts.path.rstrip('/') + '/v1/audio/transcriptions'
        # Prefer the environment so the key never sits in a synced settings file
        self.api_key = os.environ.get(API_KEY_ENV) or api_key or ''
        self.require_tailscale = require_tailscale
        self.connect_timeout = connect_timeout
        self.timeout = timeout
        self.retry_after = retry_after
        self.local_engine = local_engine
        self.vad_manager = vad_manager
        self.log_transcriptions = log_transcriptions
        self.logger = logging.getLogger(__name__)

        # Set before the properties below so their setters can mirror values
        # onto the local engine without tripping over a missing attribute.
        self._language = None if language in (None, 'auto') else language
        self._initial_prompt = initial_prompt or None
        self._task = task if task in ('transcribe', 'translate') else 'transcribe'

        # When the server last failed. Within retry_after of it, recordings go
        # straight to the local engine instead of waiting out a connect timeout.
        self._last_failure = 0.0

        fallback = 'local fallback on' if local_engine else 'no local fallback'
        guard = 'Tailscale only' if require_tailscale else 'any network'
        print(f"🌐 Remote transcription: {self.url} ({guard}, {fallback})")
        if not self.api_key:
            print(f"   [!] No API key set. Set {API_KEY_ENV} to match the server's key.")

    # ---------------------------------------------------------------------
    # Settings that state_manager changes at runtime (profiles, language
    # menu, smart prompt). Mirrored onto the local engine so a fallback
    # transcription honours them too.
    # ---------------------------------------------------------------------

    @property
    def language(self):
        return self._language

    @language.setter
    def language(self, value):
        self._language = value
        if self.local_engine:
            self.local_engine.language = value

    @property
    def initial_prompt(self):
        return self._initial_prompt

    @initial_prompt.setter
    def initial_prompt(self, value):
        self._initial_prompt = value
        if self.local_engine:
            self.local_engine.initial_prompt = value

    @property
    def task(self):
        return self._task

    @task.setter
    def task(self, value):
        self._task = value
        if self.local_engine:
            self.local_engine.task = value

    # The model menu drives the local fallback model; the server picks its own
    @property
    def model_key(self):
        return self.local_engine.model_key if self.local_engine else 'remote'

    def change_model(self,
                     new_model_key: str,
                     progress_callback: Optional[Callable[[str], None]] = None):
        if self.local_engine:
            return self.local_engine.change_model(new_model_key, progress_callback)
        if progress_callback:
            progress_callback("Remote transcription: the server chooses the model")
        return False

    def is_loading(self) -> bool:
        return self.local_engine.is_loading() if self.local_engine else False

    # ---------------------------------------------------------------------
    # Transcription
    # ---------------------------------------------------------------------

    # Remote first; local engine when the server is down or recently failed
    def transcribe_audio(self, audio_data: Optional[np.ndarray]) -> Optional[str]:
        if audio_data is None or len(audio_data) == 0:
            self.logger.warning("No audio data to transcribe")
            return None

        # Skip silent recordings here rather than uploading them
        if self.vad_manager and self.vad_manager.is_available():
            if not self.vad_manager.check_audio_for_speech(audio_data):
                print("   ✗ No speech detected, skipping transcription")
                return None

        if self._recently_failed():
            return self._transcribe_locally(audio_data, "server failed recently")

        try:
            text = self._transcribe_remotely(audio_data)
        except RemoteTranscriptionError as e:
            self._last_failure = time.monotonic()
            self.logger.warning(f"Remote transcription failed: {e}")
            print(f"   [!] Remote transcription failed: {e}")
            return self._transcribe_locally(audio_data, "remote failed")

        self._last_failure = 0.0
        return text

    def _recently_failed(self) -> bool:
        return bool(self._last_failure) and time.monotonic() - self._last_failure < self.retry_after

    def _transcribe_locally(self, audio_data: np.ndarray, reason: str) -> Optional[str]:
        if not self.local_engine:
            print(f"   ✗ No transcription: {reason} and local fallback is off")
            return None
        print(f"   ↩ Transcribing locally ({reason})")
        return self.local_engine.transcribe_audio(audio_data)

    # Uploads the recording as WAV and returns the server's text
    def _transcribe_remotely(self, audio_data: np.ndarray) -> Optional[str]:
        connect_host = self.host
        if self.require_tailscale:
            try:
                # Connect to the checked address, not the name, so a DNS change
                # between the check and the connect cannot leave the tailnet.
                connect_host = tailscale.require_tailscale_host(self.host, self.port)[0]
            except ConnectionError as e:
                raise RemoteTranscriptionError(str(e)) from e

        fields = {'model': 'whisper-1', 'response_format': 'json'}
        if self._language:
            fields['language'] = self._language
        if self._initial_prompt:
            fields['prompt'] = self._initial_prompt
        if self._task == 'translate':
            self.logger.info("Translate task is not sent to the server; it transcribes")
        body, content_type = _build_multipart(fields, _encode_wav(audio_data))

        headers = {'Content-Type': content_type, 'Content-Length': str(len(body))}
        if self.api_key:
            headers['Authorization'] = f'Bearer {self.api_key}'

        started = time.time()
        payload = self._post(connect_host, body, headers)
        try:
            text = (json.loads(payload).get('text') or '').strip()
        except (ValueError, AttributeError) as e:
            raise RemoteTranscriptionError(f"server sent a response that is not JSON: {e}") from e

        elapsed = time.time() - started
        self.logger.info(f"Remote transcription completed in {elapsed:.2f}s")
        if self.log_transcriptions:
            self.logger.info(f"Transcribed text: '{text}'")
        else:
            self.logger.info(f"Transcribed {len(text)} chars")

        if not text:
            return None
        print(f"   ✓ Transcribed (remote, {elapsed:.1f}s): '{text}'")
        return text

    # One HTTP POST with separate connect and read timeouts, so an offline
    # server fails within connect_timeout while a long recording still has time.
    def _post(self, connect_host: str, body: bytes, headers: dict) -> bytes:
        if self.scheme == 'https':
            # Certificates are issued for the name, so TLS keeps it for SNI
            conn = http.client.HTTPSConnection(self.host, self.port, timeout=self.connect_timeout)
        else:
            conn = http.client.HTTPConnection(connect_host, self.port, timeout=self.connect_timeout)
        try:
            try:
                conn.connect()
            except OSError as e:
                raise RemoteTranscriptionError(f"could not connect to {self.host}:{self.port} ({e})") from e
            conn.sock.settimeout(self.timeout)
            headers = dict(headers, Host=f'{self.host}:{self.port}')
            try:
                conn.request('POST', self.path, body=body, headers=headers)
                response = conn.getresponse()
                payload = response.read()
            except OSError as e:
                raise RemoteTranscriptionError(f"request to {self.host} failed ({e})") from e
            if response.status == 401:
                raise RemoteTranscriptionError(f"server rejected the API key (check {API_KEY_ENV})")
            if response.status != 200:
                snippet = payload[:200].decode('utf-8', 'replace')
                raise RemoteTranscriptionError(f"server returned HTTP {response.status}: {snippet}")
            return payload
        finally:
            conn.close()


# -------------------------------------------------------------------------
# Request encoding
# -------------------------------------------------------------------------

# 16 kHz mono float32 to 16-bit PCM WAV: a quarter of the raw float size and
# readable by the server's stdlib fallback decoder.
def _encode_wav(audio_data: np.ndarray) -> bytes:
    samples = np.asarray(audio_data, dtype=np.float32).flatten()
    pcm = (np.clip(samples, -1.0, 1.0) * 32767).astype('<i2')
    buffer = io.BytesIO()
    with wave.open(buffer, 'wb') as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(SAMPLE_RATE)
        wav.writeframes(pcm.tobytes())
    return buffer.getvalue()


# multipart/form-data body in the shape of the OpenAI transcription API
def _build_multipart(fields: dict, wav_bytes: bytes):
    boundary = f'whisperlocal{uuid.uuid4().hex}'
    lines = []
    for name, value in fields.items():
        lines.append(
            f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'
            .encode('utf-8'))
    lines.append(
        f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="audio.wav"\r\n'
        f'Content-Type: audio/wav\r\n\r\n'.encode('utf-8'))
    lines.append(wav_bytes)
    lines.append(f'\r\n--{boundary}--\r\n'.encode('utf-8'))
    return b''.join(lines), f'multipart/form-data; boundary={boundary}'
