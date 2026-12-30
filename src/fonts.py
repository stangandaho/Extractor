# -*- coding: utf-8 -*-

import os

from qgis.PyQt.QtGui import QFontDatabase

from .DialogMessage import PLUGIN_DIR

FAMILY = 'Montserrat'
_loaded = []


def apply(window):
    """Use Montserrat in a window, bold for buttons."""
    if not _loaded:
        _loaded.extend(
            QFontDatabase.addApplicationFont(os.path.join(PLUGIN_DIR, 'fonts', name))
            for name in ('Montserrat-Regular.ttf', 'Montserrat-Bold.ttf')
        )
    if -1 not in _loaded:
        window.setStyleSheet(
            '* {{ font-family: "{}"; font-size: 10pt; }} '
            'QPushButton {{ font-weight: bold; }}'.format(FAMILY)
        )
