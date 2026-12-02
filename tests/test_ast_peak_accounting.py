import contextlib
import unittest
from unittest.mock import Mock
from types import SimpleNamespace

import numpy as np

from src.perception.ast_audio_detector import _ASTRunner


class ASTPeakAccountingTests(unittest.TestCase):
    def test_inference_does_not_reset_global_cuda_peak(self):
        runner = _ASTRunner.__new__(_ASTRunner)
        cuda = SimpleNamespace(reset_peak_memory_stats=Mock(),max_memory_allocated=Mock(return_value=123))
        tensor = SimpleNamespace(to=lambda device: object())
        output = SimpleNamespace(cpu=lambda: SimpleNamespace(numpy=lambda: np.zeros((1,527))))
        runner.torch = SimpleNamespace(cuda=cuda,inference_mode=contextlib.nullcontext,sigmoid=lambda _:output)
        runner.device = 'cuda'
        runner.extractor = lambda *a,**k: SimpleNamespace(input_values=tensor)
        runner.model = lambda **kwargs: SimpleNamespace(logits=object())
        self.assertEqual(runner(np.zeros(16000,dtype=np.float32)).shape,(527,))
        cuda.reset_peak_memory_stats.assert_not_called()
        self.assertEqual(runner.last_gpu_peak_bytes,123)


if __name__ == '__main__': unittest.main()
