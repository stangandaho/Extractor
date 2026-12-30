# -*- coding: utf-8 -*-
"""Storage of the results."""

import os
import shutil
import tempfile

import pandas as pd

from .extraction import ExtractionError

MAX_ROWS_IN_MEMORY = 200000
MIN_FREE_DISK = 500 * 1024 * 1024


class ResultStore:

    def __init__(self, max_rows=MAX_ROWS_IN_MEMORY):
        self.max_rows = max_rows
        self.rows = 0
        self.path = None
        self._pieces = []
        self._preview = None

    def add(self, frame):
        if frame.empty:
            if not self._pieces and self._preview is None:
                self._pieces.append(frame)
            return
        self.rows += len(frame)
        if self.path is None:
            self._pieces.append(frame)
            if self.rows > self.max_rows:
                self._spill()
        else:
            self._write(frame, header=False)

    def _spill(self):
        frame = self._concat()
        handle, self.path = tempfile.mkstemp(prefix='extractor_', suffix='.csv')
        os.close(handle)
        self._write(frame, header=True)
        self._preview = frame.head(self.max_rows).copy()
        self._pieces = []

    def _write(self, frame, header):
        if shutil.disk_usage(os.path.dirname(self.path)).free < MIN_FREE_DISK:
            raise ExtractionError(
                "Not enough free disk space to hold the result. "
                "Use a smaller area or zonal statistics."
            )
        frame.to_csv(self.path, mode='a', header=header, index=False, encoding='utf-8')

    def _concat(self):
        pieces = [p for p in self._pieces if not p.empty] or self._pieces[:1]
        return pd.concat(pieces, ignore_index=True) if pieces else pd.DataFrame()

    @property
    def truncated(self):
        """True if frame() holds only the first rows."""
        return self.path is not None

    def frame(self):
        if self._preview is None:
            self._preview = self._concat()
            self._pieces = [self._preview]
        return self._preview

    def save(self, target):
        if self.path is not None:
            shutil.copyfile(self.path, target)
        else:
            self.frame().to_csv(target, index=False, encoding='utf-8')

    def close(self):
        if self.path is not None:
            try:
                os.remove(self.path)
            except OSError:
                pass
            self.path = None
