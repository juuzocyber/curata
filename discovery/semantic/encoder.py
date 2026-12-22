"""Local text encoder for BGE-family models (ONNX Runtime + Hugging Face tokenizers, no other runtime).

Used by the library builder for documents and by Curata for query text, so both sides embed identically.
CLS pooling and L2 normalisation, as the BGE authors specify; queries (not documents) get the model's
retrieval instruction. Nothing is sent anywhere: the model file ships inside the discovery library.
"""
from __future__ import annotations

import os
import threading
from pathlib import Path
from typing import Sequence

QUERY_INSTRUCTION = {"bge": "Represent this sentence for searching relevant passages: ", "e5": "query: "}
DOCUMENT_PREFIX = {"e5": "passage: "}          # multilingual-e5 is trained with these prefixes; bge-m3 uses none
MEAN_POOLED = frozenset({"e5"})                # e5: mean pooling; bge and bge-m3: [CLS]


class EncoderUnavailable(RuntimeError):
    pass


def disable_runtime_telemetry() -> None:
    """ONNX Runtime 1.32 ships a telemetry uploader (Microsoft OneCollector). Curata sends nothing off the server,
    so it is switched off before the library is imported (the image also sets ORT_DISABLE_TELEMETRY=1)."""
    import os
    os.environ["ORT_DISABLE_TELEMETRY"] = "1"


class Encoder:
    def __init__(self, model_dir: str | Path, *, threads: int = 2, device: str = "cpu", max_tokens: int = 512,
                 family: str = "bge", model_file: str | None = None) -> None:
        try:
            import numpy as np  # noqa: F401
            disable_runtime_telemetry()
            import onnxruntime as ort
            if hasattr(ort, "disable_telemetry_events"):
                ort.disable_telemetry_events()
            from tokenizers import Tokenizer
        except ImportError as e:   # the runtime image may not carry the optional semantic dependencies
            raise EncoderUnavailable(f"semantic runtime dependencies missing: {e}") from e
        model_dir = Path(model_dir)
        onnx = model_dir / model_file if model_file else next(
            (model_dir / n for n in ("model.onnx", "model_optimized.onnx", "model_quantized.onnx")
             if (model_dir / n).exists()), None)
        if onnx is None or not onnx.exists() or not (model_dir / "tokenizer.json").exists():
            raise EncoderUnavailable(f"model files missing in {model_dir}")
        self.family, self.max_tokens = family, max_tokens
        self.tokenizer = Tokenizer.from_file(str(model_dir / "tokenizer.json"))
        self.tokenizer.enable_truncation(max_length=max_tokens)
        self.tokenizer.enable_padding(pad_id=0, pad_token="[PAD]")
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = max(1, threads)
        opts.inter_op_num_threads = 1
        opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
        providers = ["CPUExecutionProvider"]
        if device == "dml":
            providers = ["DmlExecutionProvider", "CPUExecutionProvider"]
            opts.enable_mem_pattern = False
            opts.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
        elif device == "cuda":
            providers = ["CUDAExecutionProvider", "CPUExecutionProvider"]
        self.session = ort.InferenceSession(str(onnx), sess_options=opts, providers=providers)
        self.inputs = {i.name for i in self.session.get_inputs()}
        self.model_path = onnx
        self._lock = threading.Lock()

    def _run(self, texts: Sequence[str]):
        import numpy as np
        enc = self.tokenizer.encode_batch(list(texts))
        ids = np.asarray([e.ids for e in enc], dtype=np.int64)
        mask = np.asarray([e.attention_mask for e in enc], dtype=np.int64)
        feed = {"input_ids": ids, "attention_mask": mask}
        if "token_type_ids" in self.inputs:
            feed["token_type_ids"] = np.zeros_like(ids)
        with self._lock:
            out = self.session.run(None, feed)[0]
        if out.ndim == 3 and self.family in MEAN_POOLED:      # e5: mean of the token states under the mask
            m = mask[..., None].astype(np.float32)
            cls = (out * m).sum(axis=1) / np.maximum(m.sum(axis=1), 1e-9)
        else:
            cls = out[:, 0, :] if out.ndim == 3 else out           # bge, bge-m3: the [CLS] state
        cls = cls.astype(np.float32)
        cls /= np.maximum(np.linalg.norm(cls, axis=1, keepdims=True), 1e-12)
        return cls

    def documents(self, texts: Sequence[str], batch: int = 32):
        import numpy as np
        prefix = DOCUMENT_PREFIX.get(self.family, "")
        texts = [prefix + t for t in texts] if prefix else list(texts)
        parts = [self._run(texts[i: i + batch]) for i in range(0, len(texts), batch)]
        return np.vstack(parts) if parts else np.zeros((0, 0), dtype=np.float32)

    def query(self, text: str):
        return self._run([QUERY_INSTRUCTION.get(self.family, "") + text])[0]


def default_threads() -> int:
    return max(1, min(2, (os.cpu_count() or 2) // 2))
