import logging
import time
import threading
from typing import Optional, Callable

# pip-installed NVIDIA runtimes (nvidia-cublas-cu12, nvidia-cudnn-cu12, ...) put
# their DLLs under site-packages/nvidia/<pkg>/bin, which ctranslate2 4.7 does not
# search on Windows — its native code resolves cublas/cudnn with a plain
# LoadLibrary, so the dirs must be on PATH (add_dll_directory is not enough)
import sys
if sys.platform == "win32":
    import ctypes
    import glob
    import importlib.util
    import os
    _nvidia_spec = importlib.util.find_spec("nvidia")
    if _nvidia_spec and _nvidia_spec.submodule_search_locations:
        for _root in _nvidia_spec.submodule_search_locations:
            for _bin_dir in glob.glob(os.path.join(_root, "*", "bin")):
                os.environ["PATH"] = _bin_dir + os.pathsep + os.environ.get("PATH", "")
                for _dll in glob.glob(os.path.join(_bin_dir, "*.dll")):
                    try:
                        ctypes.CDLL(_dll)
                    except OSError:
                        pass
# On Linux the same wheels put their libraries under nvidia/<pkg>/lib, and
# ctranslate2 dlopens "libcublas.so.12" by name. LD_LIBRARY_PATH is read once at
# process start, so preload each library globally instead: a later dlopen by
# soname then finds the copy already in memory. Two passes, because a library
# can need a sibling (cublas needs cublasLt) that sorts after it.
elif sys.platform == "linux":
    import ctypes
    import glob
    import importlib.util
    import os
    _nvidia_spec = importlib.util.find_spec("nvidia")
    if _nvidia_spec and _nvidia_spec.submodule_search_locations:
        _pending = sorted(_lib for _root in _nvidia_spec.submodule_search_locations
                          for _lib in glob.glob(os.path.join(_root, "*", "lib", "lib*.so*")))
        for _attempt in range(2):
            _failed = []
            for _lib in _pending:
                try:
                    ctypes.CDLL(_lib, mode=ctypes.RTLD_GLOBAL)
                except OSError:
                    _failed.append(_lib)
            _pending = _failed

import re

import numpy as np
from faster_whisper import WhisperModel

from .safe_io import downmix_to_mono


# Whisper is prompted with the hotword list, and on a stretch it can't hear as
# speech it sometimes recites that list back on a loop: "...shown in the slices
# Power BI, Microsoft Fabric, DAX, TMDL, PBIP, DAX, TMDL, PBIP, DAX, TMDL,". The
# vad_filter cuts long silences, but it keeps gaps under 2s, pads speech by 400ms
# and passes clicks or breathing it scores as speech, so some of these still reach
# the decoder. A run is an echo when ECHO_MIN_ITEMS or more hotwords follow one
# another with nothing but punctuation between them AND one of them repeats.
# Someone listing their tools names each one once ("Power BI, Microsoft Fabric,
# DAX, TMDL, PBIP and Deneb"), so a plain list survives.
ECHO_MIN_ITEMS = 4


def strip_hotword_echo(text: str, hotwords: list) -> str:
    # Filter empty entries so an empty string cannot match between characters
    # and strip punctuation from transcripts.
    valid_hotwords = [w.strip() for w in (hotwords or []) if isinstance(w, str) and w.strip()]
    if not text or not valid_hotwords:
        return text

    # Longest first so "Power Query" wins over a shorter overlapping hotword, and
    # any whitespace inside a multi-word hotword matches
    names = '|'.join(re.escape(word).replace(r'\ ', r'\s+')
                     for word in sorted(valid_hotwords, key=len, reverse=True))
    item = rf'(?<![\w-])(?:{names})(?![\w-])'
    # The run takes the spaces either side with it, so a cut leaves one space
    run = re.compile(rf'[ \t]*{item}(?:[\s,.;]+{item}){{{ECHO_MIN_ITEMS - 1},}}[\s,.;]*',
                     re.IGNORECASE)

    def drop_if_echo(match):
        said = [' '.join(name.lower().split())
                for name in re.findall(item, match.group(0), re.IGNORECASE)]
        return ' ' if len(set(said)) < len(said) else match.group(0)

    return run.sub(drop_if_echo, text).strip()


class WhisperEngine:
    def __init__(self,
                 model_key: str = "tiny",
                 device: str = "cpu",
                 compute_type: str = "int8",
                 language: str = None,
                 beam_size: int = 5,
                 initial_prompt: str = "",
                 hotwords: list = None,
                 task: str = "transcribe",
                 vad_filter: bool = True,
                 vad_manager = None,
                 model_registry = None,
                 log_transcriptions: bool = False):

        self.model_key = model_key
        self.device = device
        self.compute_type = compute_type
        self.language = None if language == 'auto' else language
        self.beam_size = beam_size
        self.initial_prompt = initial_prompt or None
        cleaned_hotwords = [w.strip() for w in (hotwords or []) if isinstance(w, str) and w.strip()]
        self.hotwords = ", ".join(cleaned_hotwords) if cleaned_hotwords else None
        self.hotword_list = cleaned_hotwords
        self.task = task if task in ('transcribe', 'translate') else 'transcribe'
        self.vad_filter = vad_filter
        self.model = None
        self.logger = logging.getLogger(__name__)
        self.registry = model_registry
        self.log_transcriptions = log_transcriptions

        self._loading_thread = None
        self._progress_callback = None

        self.vad_manager = vad_manager

        self._load_model()
    
    def _get_model_source(self, model_key: str) -> str:
        if self.registry:
            return self.registry.get_source(model_key)
        return model_key

    def _is_model_cached(self, model_key: str = None) -> bool:
        if model_key is None:
            model_key = self.model_key
        if self.registry:
            return self.registry.is_model_cached(model_key)
        return False

    def _load_model(self):
        try:
            print(f"🧠 Loading Whisper AI model [{self.model_key}]...")

            was_cached = self._is_model_cached()
            if not was_cached:
                print("Downloading model, this may take a few minutes....")

            model_source = self._get_model_source(self.model_key)
            self.model = WhisperModel(
                model_source,
                device=self.device,
                compute_type=self.compute_type
            )

            if not was_cached:
                print("\n")  # Workaround for download status bar misplacement

            print(f"   ✓ Whisper model [{self.model_key}] ready!")
            device_label = "GPU" if self.device == "cuda" else "CPU"
            print(f"   ✓ Running on {device_label} with {self.compute_type} precision")
            # Log it as well as printing it. The console scrolls away and bug reports
            # ship app.log, so a precision mismatch (int8 left over from a CPU setup
            # on a machine that has since moved to CUDA) was previously invisible.
            # CTranslate2 also resolves a requested type to what the device supports,
            # so record the effective one: "int8" on CUDA is really int8_float16.
            try:
                effective = self.model.model.compute_type
            except Exception:
                effective = 'unknown'
            self.logger.info(
                f"Model [{self.model_key}] loaded on {self.device} "
                f"(requested compute_type={self.compute_type}, effective={effective})")
            self._warmup()

        except Exception as e:
            self.logger.error(f"Failed to load Whisper model: {e}")
            raise
    
    def _load_model_async(self,
                          new_model_key: str,
                          progress_callback: Optional[Callable[[str], None]] = None):
        def _background_loader():
            # Capture before any callback so the except handler can always restore
            # it (a progress_callback that raises must not cause UnboundLocalError).
            old_model_key = self.model_key
            try:
                if progress_callback:
                    progress_callback("Checking model cache...")

                was_cached = self._is_model_cached(new_model_key)

                if progress_callback:
                    if was_cached:
                        progress_callback("Loading cached model...")
                    else:
                        progress_callback("Downloading model...")

                self.logger.info(f"Loading Whisper model: {new_model_key} (async)")

                model_source = self._get_model_source(new_model_key)
                new_model = WhisperModel(
                    model_source,
                    device=self.device,
                    compute_type=self.compute_type
                )
                self.model = new_model

                self.model_key = new_model_key
                self.logger.info(f"Whisper model [{new_model_key}] loaded successfully (async)")

                if progress_callback:
                    progress_callback("Model ready!")

            except Exception as e:
                self.model_key = old_model_key
                self.logger.error(f"Failed to load Whisper model async: {e}")
                if progress_callback:
                    progress_callback(f"Failed to load model: {e}")
                raise
            finally:
                self._loading_thread = None
                self._progress_callback = None

        if self._loading_thread and self._loading_thread.is_alive():
            self.logger.warning("Model loading already in progress, ignoring new request")
            return
        
        self._progress_callback = progress_callback
        self._loading_thread = threading.Thread(target=_background_loader, daemon=True)
        self._loading_thread.start()
    
    def is_loading(self) -> bool:
        return self._loading_thread is not None and self._loading_thread.is_alive()
    

    # Decode a second of silence at load. It pays the one-off setup cost before the
    # first dictation, and it proves the model can decode at all. A model loads on
    # CUDA without cuBLAS; its first decode then raises, and every decode after it
    # in the process hangs. So a failure here stops the load, and on CUDA main
    # offers a GPU reinstall or a CPU fallback, rather than freezing at dictation.
    def _warmup(self):
        silent = np.zeros(16000, dtype=np.float32)
        t0 = time.time()
        try:
            segments, _ = self.model.transcribe(
                silent, language=self.language, beam_size=1, vad_filter=False
            )
            for _ in segments:
                pass
        except Exception as e:
            raise RuntimeError(
                f"Whisper model loaded on {self.device} but cannot decode: {e}") from e
        self.logger.info(f"Whisper warmup completed in {time.time() - t0:.2f}s")

    def transcribe_audio(self,
                         audio_data: np.ndarray) -> Optional[str]:
        if self.model is None:
            return None
        
        if audio_data is None or len(audio_data) == 0:
            self.logger.warning("No audio data to transcribe")
            return None
        
        try:
            speech_detected = True
            if self.vad_manager and self.vad_manager.is_available():
                speech_detected = self.vad_manager.check_audio_for_speech(audio_data)
            
            if not speech_detected:
                print("   ✗ No speech detected, skipping transcription")
                return None
                       
            start_time = time.time() # Time transcription for user feedback
            
            # Prep audio for faster-whisper (downmix stereo rather than interleaving)
            audio_data = downmix_to_mono(audio_data).astype(np.float32)
            
            # vad_filter runs faster-whisper's Silero VAD to cut non-speech out
            # before decoding. The TEN VAD precheck above can't do this job: it only
            # asks whether the recording holds ANY speech. Whisper decodes a long
            # quiet stretch (key held after you stop talking) as invented text, and
            # with hotwords set it recites the hotword list in a loop: "Power BI,
            # Microsoft Fabric, DAX, TMDL, PBIP, DAX, TMDL, PBIP, ..."
            transcribe_kwargs = dict(
                beam_size=self.beam_size,
                language=self.language,
                task=self.task,
                condition_on_previous_text=False,
                vad_filter=self.vad_filter,
            )
            if self.initial_prompt:
                transcribe_kwargs["initial_prompt"] = self.initial_prompt
            if self.hotwords:
                transcribe_kwargs["hotwords"] = self.hotwords

            segments, info = self.model.transcribe(audio_data, **transcribe_kwargs)
            
            transcribed_text = ""
            for segment in segments:
                transcribed_text += segment.text
            
            transcribed_text = transcribed_text.strip()
            
            end_time = time.time()
            transcription_time = end_time - start_time

            # Log some info about what we transcribed
            detected_language = info.language
            confidence = info.language_probability
            self.logger.info(f"Transcription complete. Language: {detected_language} (confidence: {confidence:.2f}) - Time: {transcription_time:.2f}s")
            if self.log_transcriptions:
                self.logger.info(f"Transcribed text: '{transcribed_text}'")
            else:
                self.logger.info(f"Transcribed {len(transcribed_text)} chars")

            # Cut any recital of the hotword prompt before the text goes anywhere.
            # The raw decode is logged above, so the dropped part stays traceable.
            echo_free = strip_hotword_echo(transcribed_text, self.hotword_list)
            if echo_free != transcribed_text:
                self.logger.warning(
                    f"Dropped a hotword echo from the transcript "
                    f"({len(transcribed_text) - len(echo_free)} chars)")
                transcribed_text = echo_free

            if transcribed_text:
                print(f"   ✓ Transcribed: '{transcribed_text}'")
                return transcribed_text
            else:
                self.logger.info("Transcription was empty")
                return None
                
        except Exception as e:
            self.logger.error(f"Transcription failed: {e}")
            return None
    
    
    def change_model(self,
                     new_model_key: str,
                     progress_callback: Optional[Callable[[str], None]] = None):
        
        if new_model_key == self.model_key:
            if progress_callback:
                progress_callback("Model already loaded")
            return
        
        self._load_model_async(new_model_key, progress_callback)
    