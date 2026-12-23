# local_server.py
# Local OpenAI-compatible Whisper API server. Started by `whisper-local --serve`.
# Implements the minimal subset of the OpenAI audio API that real-world tools
# (Cursor, Open WebUI, n8n, the openai Python SDK) actually call:
#
#   POST /v1/audio/transcriptions  — multipart upload, returns {text} or text
#   GET  /v1/models                — minimal model listing
#   GET  /health                   — liveness probe for tools that ping first
#
# Built on stdlib http.server so we don't add Flask/FastAPI as a hard dep.
# The multipart parser is hand-rolled to keep dependencies tight.

import hmac
import io
import ipaddress
import json
import logging
import os
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

from .whisper_engine_remote import IDENTITY_PATH, identity_proof

logger = logging.getLogger(__name__)

# Bound to loopback by default — this is a *local* tool and binding to 0.0.0.0
# would expose your Whisper model to the network. Override via --serve-host
# only if you understand the implications: any non-loopback host requires
# WHISPER_LOCAL_API_KEY, and the router should not forward the port.
DEFAULT_HOST = '127.0.0.1'
DEFAULT_PORT = 7777

# Hard cap on request body size. Even bound to loopback, a buggy or hostile
# local client could send a huge Content-Length and exhaust memory, so we
# refuse anything larger than this before reading the body. 500 MB is far
# beyond any realistic audio upload (an hour of 16 kHz mono WAV is ~115 MB).
MAX_UPLOAD_BYTES = 500 * 1024 * 1024

# Per-connection read timeout so a stalled or slow-loris client cannot tie up
# a server worker thread indefinitely while sending request headers or body.
REQUEST_TIMEOUT_SECONDS = 60

# Shared secret for clients on other machines, sent as "Authorization: Bearer".
# Read from the environment only, never from the synced settings file.
API_KEY_ENV = 'WHISPER_LOCAL_API_KEY'


# Loopback hosts may run without an API key; anything else may not
def _is_loopback(host: str) -> bool:
    if host == 'localhost':
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


# Reads and drops a request body without holding it in memory. Oversized or
# malformed lengths are left unread; the connection closes after the reply.
def _discard_body(handler):
    try:
        remaining = int(handler.headers.get('Content-Length', '0'))
    except ValueError:
        remaining = 0
    if remaining < 0 or remaining > MAX_UPLOAD_BYTES:
        handler.close_connection = True
        return
    while remaining > 0:
        chunk = handler.rfile.read(min(remaining, 64 * 1024))
        if not chunk:
            break
        remaining -= len(chunk)


# Constant-time check of the request's bearer token against the server key
def _is_authorised(headers, api_key: str) -> bool:
    if not api_key:
        return True
    supplied = headers.get('Authorization', '')
    if not supplied.startswith('Bearer '):
        return False
    return hmac.compare_digest(supplied[len('Bearer '):].encode('utf-8'), api_key.encode('utf-8'))


# Public entry point. Builds the Whisper engine once at startup (warm cache,
# fast subsequent transcriptions), then enters the http.server forever loop.
# Returns 1 on init/bind failure, 0 on graceful Ctrl+C shutdown.
def run_server(host: str = DEFAULT_HOST, port: int = DEFAULT_PORT) -> int:
    print("\n🌐 Whisper Local — local OpenAI-compatible API server")
    print("─" * 60)

    api_key = os.environ.get(API_KEY_ENV, '')
    if not api_key and not _is_loopback(host):
        print(f"❌ Refusing to listen on {host} without an API key.")
        print(f"   Set {API_KEY_ENV} (e.g. a random 32+ character string) and use the same value on each client.")
        return 1

    try:
        engine = _build_engine()
    except Exception as e:
        print(f"❌ Could not initialise Whisper engine: {e}")
        return 1

    handler_cls = _make_handler(engine, api_key)
    try:
        httpd = ThreadingHTTPServer((host, port), handler_cls)
    except OSError as e:
        print(f"❌ Could not bind {host}:{port} — {e}")
        return 1

    print(f"✅ Listening on http://{host}:{port}")
    print(f"   POST /v1/audio/transcriptions   — OpenAI-compatible Whisper endpoint")
    print(f"   GET  /v1/models                 — list available models")
    print(f"   GET  /health                    — liveness check")
    print(f"   API key: {'required' if api_key else 'off (loopback only)'}")
    print("\n   Press Ctrl+C to stop.\n")

    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\n   Shutting down server…")
        httpd.shutdown()
    return 0


# Constructs the Whisper engine from the user's saved config. Reuses the same
# config + backend selection logic as the dictation app, so --serve always uses
# the same model the user chose for dictation. Disables VAD silence-timeout
# (server requests are bounded by the uploaded file, not silence).
def _build_engine():
    from .config_manager import ConfigManager
    from .model_registry import ModelRegistry
    from .voice_activity_detection import VadManager
    from .whisper_engine import WhisperEngine

    cm = ConfigManager(quiet=True)
    whisper_cfg = cm.get_whisper_config()
    vad_cfg = cm.get_vad_config()
    registry = ModelRegistry(
        whisper_models_config=whisper_cfg.get('models', {}),
        streaming_models_config={},
    )
    vad_manager = VadManager(
        vad_precheck_enabled=False, vad_realtime_enabled=False,
        vad_onset_threshold=vad_cfg.get('vad_onset_threshold', 0.5),
        vad_offset_threshold=vad_cfg.get('vad_offset_threshold', 0.5),
        vad_min_speech_duration=vad_cfg.get('vad_min_speech_duration', 0.1),
        vad_silence_timeout_seconds=999.0,
    )

    backend = whisper_cfg.get('backend', 'faster_whisper')
    if backend == 'whisper_cpp':
        from .whisper_engine_cpp import WhisperEngineCpp
        engine = WhisperEngineCpp(
            model_key=whisper_cfg['model'], device=whisper_cfg['device'],
            compute_type=whisper_cfg['compute_type'],
            language=whisper_cfg.get('language', 'auto'),
            beam_size=whisper_cfg.get('beam_size', 5),
            initial_prompt=whisper_cfg.get('initial_prompt', ''),
            hotwords=whisper_cfg.get('hotwords', []),
            task=whisper_cfg.get('task', 'transcribe'),
            vad_manager=vad_manager, model_registry=registry,
        )
    else:
        engine = WhisperEngine(
            model_key=whisper_cfg['model'], device=whisper_cfg['device'],
            compute_type=whisper_cfg['compute_type'],
            language=whisper_cfg.get('language', 'auto'),
            beam_size=whisper_cfg.get('beam_size', 5),
            initial_prompt=whisper_cfg.get('initial_prompt', ''),
            hotwords=whisper_cfg.get('hotwords', []),
            task=whisper_cfg.get('task', 'transcribe'),
            vad_filter=whisper_cfg.get('vad_filter', True),
            vad_manager=vad_manager, model_registry=registry,
        )
    print(f"   Backend = {backend}  ·  model = {whisper_cfg['model']}  ·  device = {whisper_cfg['device']}")
    return engine


# Factory that returns a per-server BaseHTTPRequestHandler subclass bound to
# our engine. We use a factory (not module-level globals) so multiple servers
# could in principle coexist with different configs.
def _make_handler(engine, api_key: str = ''):

    # Single lock across requests — Whisper inference is single-threaded per
    # model instance, and serialising here gives predictable latency. If you
    # need parallel throughput, run multiple servers on different ports.
    transcribe_lock = threading.Lock()

    class Handler(BaseHTTPRequestHandler):

        # Applied automatically by StreamRequestHandler.setup() via socket.settimeout.
        timeout = REQUEST_TIMEOUT_SECONDS

        def log_message(self, fmt, *args):
            logger.debug(f"[server] {self.address_string()} {fmt % args}")

        def do_GET(self):
            path = urlsplit(self.path).path
            if path == IDENTITY_PATH:
                self._identity()
            elif path == '/health':
                self._json(200, {'status': 'ok'})
            elif path == '/v1/models':
                self._json(200, {
                    'object': 'list',
                    'data': [{'id': 'whisper-1', 'object': 'model', 'owned_by': 'whisper-local'}],
                })
            else:
                self._json(404, {'error': {'message': 'Not found', 'type': 'not_found'}})

        def do_POST(self):
            # Checked before reading the body, so an unauthorised client
            # cannot make the server buffer a large upload
            if not _is_authorised(self.headers, api_key):
                # Discard the body in small chunks: never buffered, but read so
                # the client gets the 401 instead of a reset connection
                _discard_body(self)
                self._json(401, {'error': {'message': 'Invalid or missing API key', 'type': 'invalid_api_key'}})
                return
            path = urlsplit(self.path).path
            if path != '/v1/audio/transcriptions':
                self._json(404, {'error': {'message': 'Not found', 'type': 'not_found'}})
                return

            try:
                fields = _parse_multipart(self)
            except TimeoutError:
                self._json(408, {'error': {'message': 'Request body read timed out', 'type': 'timeout'}})
                return
            except Exception as e:
                self._json(400, {'error': {'message': f'Bad multipart: {e}', 'type': 'invalid_request_error'}})
                return

            audio_bytes = fields.get('file', {}).get('data')
            if not audio_bytes:
                self._json(400, {'error': {'message': "Missing 'file' field", 'type': 'invalid_request_error'}})
                return

            response_format = (fields.get('response_format', {}).get('value') or 'json').lower()
            language = fields.get('language', {}).get('value')
            prompt = fields.get('prompt', {}).get('value') or ''

            try:
                audio_array = _decode_audio(audio_bytes)
            except Exception as e:
                self._json(400, {'error': {'message': f'Could not decode audio: {e}', 'type': 'invalid_request_error'}})
                return

            with transcribe_lock:
                old_lang = engine.language
                old_prompt = engine.initial_prompt
                try:
                    # Honor explicit language='auto' by clearing the engine override
                    # so Whisper auto-detects instead of reusing the server default.
                    if language:
                        engine.language = None if language.strip().lower() == 'auto' else language.strip()
                    if prompt:
                        engine.initial_prompt = prompt
                    text = engine.transcribe_audio(audio_array) or ''
                finally:
                    engine.language = old_lang
                    engine.initial_prompt = old_prompt

            if response_format == 'text':
                self._text(200, text)
            else:
                self._json(200, {'text': text})

        # Proves to a dictation client that this is its server: signs the
        # client's nonce with the shared key, so the client can check before
        # it sends any audio. Needs no auth; the proof reveals nothing.
        def _identity(self):
            if not api_key:
                self._json(404, {'error': {'message': 'No API key configured', 'type': 'not_found'}})
                return
            nonce = (parse_qs(urlsplit(self.path).query).get('nonce') or [''])[0]
            if not 16 <= len(nonce) <= 128:
                self._json(400, {'error': {'message': 'nonce must be 16-128 characters', 'type': 'invalid_request_error'}})
                return
            self._json(200, {'proof': identity_proof(api_key, nonce)})

        def _json(self, status, payload):
            body = json.dumps(payload).encode('utf-8')
            self.send_response(status)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _text(self, status, body):
            data = (body or '').encode('utf-8')
            self.send_response(status)
            self.send_header('Content-Type', 'text/plain; charset=utf-8')
            self.send_header('Content-Length', str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    return Handler


# Hand-rolled multipart/form-data parser. The OpenAI Whisper API uploads always
# look like a few small text fields + one binary `file` field, so we don't need
# a streaming parser. Returns {field_name: {'value': str, 'data': bytes}}.
def _parse_multipart(handler):
    ctype = handler.headers.get('Content-Type', '')
    if 'multipart/form-data' not in ctype:
        raise ValueError('Expected multipart/form-data')

    boundary = None
    for part in ctype.split(';'):
        part = part.strip()
        if part.lower().startswith('boundary='):
            boundary = part.split('=', 1)[1].strip().strip('"')
            break
    if not boundary:
        raise ValueError('No boundary in Content-Type')

    length = int(handler.headers.get('Content-Length', '0'))
    # Reject negative too: read(-1) would drain the whole socket, defeating the cap.
    if length < 0 or length > MAX_UPLOAD_BYTES:
        raise ValueError(
            f'Invalid/oversized payload: {length} bytes (limit {MAX_UPLOAD_BYTES})'
        )
    raw = handler.rfile.read(length)
    sep = b'--' + boundary.encode('latin-1')
    fields = {}

    for chunk in raw.split(sep):
        # Strip AT MOST one leading CRLF (after the boundary line) and one
        # trailing CRLF (before the next boundary). Using .strip(b'\r\n') would
        # silently delete legitimate 0x0D/0x0A bytes at the end of binary audio.
        if chunk.startswith(b'\r\n'):
            chunk = chunk[2:]
        if chunk.endswith(b'\r\n'):
            chunk = chunk[:-2]
        if not chunk or chunk == b'--':
            continue
        try:
            header_blob, _, body = chunk.partition(b'\r\n\r\n')
            headers = {}
            for line in header_blob.split(b'\r\n'):
                if b':' in line:
                    k, v = line.split(b':', 1)
                    headers[k.strip().lower().decode('latin-1', 'replace')] = v.strip().decode('latin-1', 'replace')
            disp = headers.get('content-disposition', '')
            name = None
            for piece in disp.split(';'):
                piece = piece.strip()
                if piece.startswith('name='):
                    name = piece.split('=', 1)[1].strip().strip('"')
                    break
            if not name:
                continue
            # Do NOT strip trailing CRLF or '-' from body again: the single
            # boundary CRLF was already removed from chunk above, so any
            # remaining trailing bytes belong to the payload itself.
            entry = {'value': body.decode('utf-8', 'replace'), 'data': body}
            fields[name] = entry
        except Exception:
            continue
    return fields


# Resamples audio to 16 kHz mono float32; raises on failure instead of silently
# passing wrong-rate audio to Whisper (which produces garbled transcripts).
def _resample_to_16k(audio, orig_sr: int):
    import numpy as np
    try:
        import soxr
    except ImportError as e:
        logger.error(f"Cannot resample {orig_sr} Hz audio to 16000 Hz: soxr is not installed")
        raise RuntimeError(f"Resampling from {orig_sr} Hz requires 'soxr'") from e
    try:
        return soxr.resample(audio, orig_sr, 16000).astype(np.float32)
    except Exception as e:
        logger.error(f"Resampling from {orig_sr} Hz to 16000 Hz failed: {e}")
        raise RuntimeError(f"Failed to resample audio from {orig_sr} Hz to 16000 Hz: {e}") from e


# Decode the uploaded audio bytes to a 16 kHz mono float32 numpy array (the
# format Whisper expects). Prefers `soundfile` (handles wav/flac/ogg/etc.), falls
# back to stdlib `wave` for plain WAV when soundfile isn't installed.
def _decode_audio(data: bytes):
    import numpy as np
    try:
        import soundfile as sf
        with io.BytesIO(data) as buf:
            audio, sr = sf.read(buf, dtype='float32', always_2d=False)
        if audio.ndim > 1:
            audio = audio.mean(axis=1)
        if sr != 16000:
            audio = _resample_to_16k(audio, sr)
        return audio.astype(np.float32)
    except ImportError:
        return _decode_wav_fallback(data)


# Pure-stdlib WAV decoder used when soundfile (libsndfile) isn't available.
# Handles 16-bit and 32-bit PCM mono/stereo WAVs - the realistic 99% case.
def _decode_wav_fallback(data: bytes):
    import numpy as np
    import wave
    with io.BytesIO(data) as buf:
        with wave.open(buf, 'rb') as wf:
            n_channels = wf.getnchannels()
            sample_width = wf.getsampwidth()
            sr = wf.getframerate()
            frames = wf.readframes(wf.getnframes())
    if sample_width == 2:
        audio = np.frombuffer(frames, dtype=np.int16).astype(np.float32) / 32768.0
    elif sample_width == 4:
        audio = np.frombuffer(frames, dtype=np.int32).astype(np.float32) / 2147483648.0
    else:
        raise ValueError(f"Unsupported WAV sample width: {sample_width}")
    if n_channels > 1:
        audio = audio.reshape(-1, n_channels).mean(axis=1)
    if sr != 16000:
        audio = _resample_to_16k(audio, sr)
    return audio
