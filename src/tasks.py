# -*- coding: utf-8 -*-
"""Background tasks."""

import traceback

from qgis.core import Qgis, QgsFeedback, QgsMessageLog, QgsTask
from qgis.PyQt.QtCore import pyqtSignal

from .extraction import ExtractionCancelled, ExtractionError
from .gee.auth import AuthError
from .results import ResultStore


class WorkTask(QgsTask):
    """Run function(task) in a worker thread."""

    succeeded = pyqtSignal(object)
    failed = pyqtSignal(str)
    cancelled = pyqtSignal()

    def __init__(self, description, function):
        super().__init__(description, QgsTask.Flag.CanCancel)
        self.feedback = QgsFeedback()
        self._function = function
        self._result = None
        self._error = None

    def run(self):
        try:
            self._result = self._function(self)
            return True
        except ExtractionCancelled:
            return False
        except (ExtractionError, AuthError) as error:
            self._error = str(error)
        except MemoryError:
            self._error = "There is not enough memory for this extraction"
        except Exception as error:
            QgsMessageLog.logMessage(
                traceback.format_exc(), 'Extractor', Qgis.MessageLevel.Critical
            )
            self._error = "Unexpected error: {}\n\nDetails are in the Log Messages panel.".format(
                error
            )
        return False

    def cancel(self):
        self.feedback.cancel()
        super().cancel()

    def finished(self, ok):
        if ok:
            self.succeeded.emit(self._result)
        elif self._error and not self.isCanceled():
            self.failed.emit(self._error)
        else:
            self.cancelled.emit()


def store_frames(task, frames):
    store = ResultStore()
    try:
        for frame in frames:
            store.add(frame)
    except BaseException:
        store.close()
        raise
    return store
