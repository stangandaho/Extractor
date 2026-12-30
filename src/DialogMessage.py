# -*- coding: utf-8 -*-
import os

from qgis.PyQt.QtGui import QIcon
from qgis.PyQt.QtWidgets import QMessageBox

PLUGIN_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def icon(name):
    return QIcon(os.path.join(PLUGIN_DIR, 'icons', name))


def message(parent, title, text, kind=QMessageBox.Icon.Critical, details=None):
    box = QMessageBox(kind, title, text, QMessageBox.StandardButton.Ok, parent)
    box.setWindowIcon(icon('icon.svg'))
    if details:
        box.setDetailedText(details)
    box.exec()


def confirm(parent, title, text):
    yes, no = QMessageBox.StandardButton.Yes, QMessageBox.StandardButton.No
    return QMessageBox.question(parent, title, text, yes | no, no) == yes


def report_skipped(parent, skipped, what):
    if skipped:
        message(
            parent,
            "Some {} were skipped".format(what),
            "{} {} could not be used. The others were extracted.".format(len(skipped), what),
            QMessageBox.Icon.Warning,
            '\n'.join('{}: {}'.format(*item) for item in skipped),
        )
