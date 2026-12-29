"""Stands in for the embedding model: texts that share words get similar numbers."""

import re
import zlib

import numpy as np


class FakeEmbedder:
    def __init__(self, broken=False):
        self.broken = broken
        self.count = 0

    def embed(self, texts):
        if self.broken:
            raise RuntimeError("model could not be loaded")
        self.count += len(texts)
        out = np.zeros((len(texts), 384), dtype=np.float32)
        for row, text in zip(out, texts, strict=True):
            for word in re.findall(r"\w+", text.lower()):
                row[zlib.crc32(word.encode()) % 384] += 1
            row /= np.linalg.norm(row) or 1
        return out
