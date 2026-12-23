# whisper_engine_cpp.py
# Opt-in whisper.cpp backend (pip install pywhispercpp), selected
# via whisper.backend: whisper_cpp. Mirrors WhisperEngine's public API so the rest
# of the app is backend-agnostic. Better on Apple Silicon; uses GGUF models.

import logging
import os
import time
from typing import Callable, Optional

import numpy as np

from .safe_io import downmix_to_mono


class WhisperEngineCpp:
    def __init__(self,
                 model_key: str = "base.en",
                 device: str = "cpu",
                 compute_type: str = "int8",
                 language: Optional[str] = None,
                 beam_size: int = 5,
                 initial_prompt: str = "",
                 hotwords: Optional[list] = None,
                 task: str = "transcribe",
                 vad_manager=None,
                 model_registry=None,
                 log_transcriptions: bool = False):

        try:
            from pywhispercpp.model import Model
        except ImportError as e:
            raise RuntimeError(
                "whisper.cpp backend requested but pywhispercpp is not installed. "
                "Install with: pip install pywhispercpp "
                "or pip install pywhispercpp"
            ) from e

        self.model_key = model_key
        self.device = device
        self.compute_type = compute_type
        self.language = None if language in (None, 'auto') else language
        self.beam_size = beam_size
        self.initial_prompt = initial_prompt or None
        self.hotwords = [w.strip() for w in (hotwords or []) if isinstance(w, str) and w.strip()]
        self.task = task if task in ('transcribe', 'translate') else 'transcribe'
        self.log_transcriptions = log_transcriptions
        self.vad_manager = vad_manager
        self.registry = model_registry
        self.logger = logging.getLogger(__name__)
        self.model = None
        self._loading_thread = None
        self._progress_callback = None

        self._Model = Model
        n_threads = max(1, (os.cpu_count() or 4) - 1)
        self._n_threads = n_threads

        self._load_model()

    def _load_model(self):
        print(f"🧠 Loading whisper.cpp model [{self.model_key}]...")
        print(f"   (Model files auto-download from ggerganov/whisper.cpp on first use)")
        try:
            self.model = self._Model(self.model_key, n_threads=self._n_threads)
            print(f"   ✓ whisper.cpp model [{self.model_key}] ready! (threads={self._n_threads})")
            self._warmup()
        except Exception as e:
            self.logger.error(f"Failed to load whisper.cpp model '{self.model_key}': {e}")
            raise

    def _warmup(self):
        try:
            silent = np.zeros(16000, dtype=np.float32)
            t0 = time.time()
            self.model.transcribe(silent)
            self.logger.info(f"whisper.cpp warmup in {time.time() - t0:.2f}s")
        except Exception as e:
            self.logger.debug(f"whisper.cpp warmup skipped: {e}")

    def transcribe_audio(self,
                         audio_data: Optional[np.ndarray]) -> Optional[str]:
        if audio_data is None or len(audio_data) == 0:
            self.logger.warning("No audio data to transcribe")
            return None

        try:
            if self.vad_manager and self.vad_manager.is_available():
                if not self.vad_manager.check_audio_for_speech(audio_data):
                    print("   ✗ No speech detected, skipping transcription")
                    return None

            # Downmix stereo to mono instead of interleaving L/R samples.
            audio_data = downmix_to_mono(audio_data).astype(np.float32)

            kwargs = {}
            if self.language:
                kwargs['language'] = self.language
            if self.task == 'translate':
                kwargs['translate'] = True

            # whisper.cpp has no separate hotwords parameter, so append cleaned
            # hotwords to initial_prompt to bias spelling and terminology.
            prompt_parts = []
            if self.initial_prompt:
                prompt_parts.append(self.initial_prompt.strip())
            cleaned_hotwords = [w.strip() for w in (self.hotwords or []) if isinstance(w, str) and w.strip()]
            if cleaned_hotwords:
                prompt_parts.append(", ".join(cleaned_hotwords))
            combined_prompt = " ".join(p for p in prompt_parts if p)
            if combined_prompt:
                kwargs['initial_prompt'] = combined_prompt

            # pywhispercpp configures beam decoding through the beam_search dict.
            if self.beam_size and self.beam_size > 1:
                kwargs['beam_search'] = {'beam_size': int(self.beam_size), 'patience': -1.0}

            t0 = time.time()
            segments = self.model.transcribe(audio_data, **kwargs)

            parts = []
            for s in segments:
                text_chunk = getattr(s, 'text', None) or (s if isinstance(s, str) else '')
                parts.append(text_chunk)
            transcribed_text = ''.join(parts).strip()

            elapsed = time.time() - t0
            self.logger.info(f"Transcription completed in {elapsed:.1f} seconds")

            if self.log_transcriptions:
                self.logger.info(f"Transcribed: '{transcribed_text}'")
            else:
                self.logger.info(f"Transcribed {len(transcribed_text)} chars")

            return transcribed_text or None

        except Exception as e:
            self.logger.error(f"Transcription failed: {e}", exc_info=True)
            print(f"❌ Transcription failed: {e}")
            return None

    def change_model(self,
                      new_model_key: str,
                      progress_callback: Optional[Callable[[str], None]] = None) -> bool:
        if new_model_key == self.model_key:
            return False
        try:
            if progress_callback:
                progress_callback(f"Loading whisper.cpp model {new_model_key}...")
            self.model = self._Model(new_model_key, n_threads=self._n_threads)
            self.model_key = new_model_key
            self._warmup()
            if progress_callback:
                progress_callback(f"Model {new_model_key} ready")
            return True
        except Exception as e:
            self.logger.error(f"Model change failed: {e}")
            if progress_callback:
                progress_callback(f"Model change failed: {e}")
            return False

    def is_loading(self) -> bool:
        return False
