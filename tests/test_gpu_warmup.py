# Regression tests for a GPU fault that froze dictation instead of failing
# (2026-12-24). Without cuBLAS, a model still loads on CUDA; its first decode
# raises "Library cublas64_12.dll is not found", and every decode after that in
# the same process hangs. The load-time warm-up made that first decode and logged
# the error at DEBUG, so the app started as normal and froze on the first
# dictation. A failed warm-up must now stop the load and reach main's GPU
# failure handling, which offers a GPU reinstall or a CPU fallback.

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

CUBLAS_MISSING = "Library cublas64_12.dll is not found or cannot be loaded"

# The device of each model built, in order, so a test can see a CPU fallback
LOADED_ON = []


# Stands in for faster_whisper.WhisperModel on a machine without cuBLAS. It loads
# without complaint and, like the real one, decodes lazily: the error only
# surfaces once the segments are read. On CPU it decodes normally.
class ModelWithoutCublas:
    def __init__(self, model_source, device, compute_type):
        self.device = device
        self.model = SimpleNamespace(compute_type=compute_type)
        LOADED_ON.append(device)

    def transcribe(self, audio, **options):
        def segments():
            if self.device == 'cuda':
                raise RuntimeError(CUBLAS_MISSING)
            yield from ()
        return segments(), SimpleNamespace(language='en', language_probability=1.0)


class WarmupFailureTests(unittest.TestCase):
    def setUp(self):
        from whisper_key import whisper_engine
        LOADED_ON.clear()
        patcher = mock.patch.object(whisper_engine, 'WhisperModel', ModelWithoutCublas)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_engine_load_fails_when_the_warmup_decode_fails(self):
        from whisper_key.whisper_engine import WhisperEngine
        with self.assertRaisesRegex(RuntimeError, 'cublas64_12'):
            WhisperEngine(model_key='tiny', device='cuda', compute_type='float16')

    def test_cuda_warmup_failure_falls_back_to_cpu(self):
        from whisper_key import main
        whisper_config = {'model': 'tiny', 'device': 'cuda', 'compute_type': 'float16',
                          'language': 'en', 'beam_size': 5}
        # The real handler asks in the console whether to reinstall the GPU
        # packages or carry on on CPU; answering "CPU" is the path under test
        with mock.patch('whisper_key.onboarding.handle_gpu_failure') as gpu_failure:
            engine = main.setup_local_whisper_engine(
                whisper_config, vad_manager=None, model_registry=None, config_manager=object())

        gpu_failure.assert_called_once()
        self.assertIn('cublas64_12', str(gpu_failure.call_args.args[0]))
        self.assertEqual(LOADED_ON, ['cuda', 'cpu'])
        self.assertEqual(engine.device, 'cpu')


if __name__ == '__main__':
    unittest.main()
