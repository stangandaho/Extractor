# -*- coding: utf-8 -*-
import os
import tempfile

import pandas as pd
from qgis.core import QgsCoordinateReferenceSystem, QgsProject, QgsVectorFileWriter, QgsVectorLayer
from qgis.gui import QgsProjectionSelectionWidget
from qgis.PyQt.QtCore import QUrl, QUrlQuery
from qgis.PyQt.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QLabel,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)

from .DialogMessage import icon, message

SEPARATORS = [("Comma ,", ','), ("Semicolon ;", ';'), ("Tab", '\t'), ("Space", ' ')]
LONGITUDE = ('longitude', 'lon', 'long', 'lng', 'x')
LATITUDE = ('latitude', 'lat', 'y')


class Delim(QDialog):
    """Options to read a delimited text file as points."""

    def __init__(self, file_path, parent=None):
        super().__init__(parent)
        self.file_path = file_path
        self.output_path = None
        self.setWindowTitle("Delimited Text Options")
        self.setWindowIcon(icon('icon.svg'))
        self.resize(600, 500)

        self.separator = QComboBox()
        for label, value in SEPARATORS:
            self.separator.addItem(label, value)
        self.decimal = QComboBox()
        self.decimal.addItem("Point .", '.')
        self.decimal.addItem("Comma ,", ',')
        self.longitude = QComboBox()
        self.latitude = QComboBox()
        self.projection = QgsProjectionSelectionWidget(self)
        self.projection.setCrs(QgsCoordinateReferenceSystem('EPSG:4326'))
        self.table = QTableWidget()
        ok, cancel = QDialogButtonBox.StandardButton.Ok, QDialogButtonBox.StandardButton.Cancel
        self.buttons = QDialogButtonBox(ok | cancel)
        self.buttons.accepted.connect(self.load_csv)
        self.buttons.rejected.connect(self.reject)

        form = QFormLayout()
        form.addRow("Separator:", self.separator)
        form.addRow("Decimal mark:", self.decimal)
        form.addRow("Longitude (X):", self.longitude)
        form.addRow("Latitude (Y):", self.latitude)
        form.addRow("CRS:", self.projection)
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("Selected file: " + os.path.basename(file_path)))
        layout.addLayout(form)
        layout.addWidget(self.table)
        layout.addWidget(self.buttons)

        with open(file_path, encoding='utf-8', errors='replace') as source:
            header = source.readline()
        best = max(range(len(SEPARATORS)), key=lambda i: header.count(SEPARATORS[i][1]))
        self.separator.setCurrentIndex(best)
        self.separator.currentIndexChanged.connect(self.preview)
        self.preview()

    def preview(self):
        try:
            df = pd.read_csv(
                self.file_path,
                sep=self.separator.currentData(),
                nrows=10,
                dtype=str,
                encoding='utf-8',
                encoding_errors='replace',
            )
        except (ValueError, OSError):
            df = pd.DataFrame()
        names = [str(name) for name in df.columns]
        for combo, usual in ((self.longitude, LONGITUDE), (self.latitude, LATITUDE)):
            combo.clear()
            combo.addItems(names)
            for i, name in enumerate(names):
                if name.strip().lower() in usual:
                    combo.setCurrentIndex(i)
                    break
        self.table.setRowCount(len(df))
        self.table.setColumnCount(len(names))
        self.table.setHorizontalHeaderLabels(names)
        for row in range(len(df)):
            for column in range(len(names)):
                self.table.setItem(row, column, QTableWidgetItem(str(df.iat[row, column])))

    def load_csv(self):
        url = QUrl.fromLocalFile(self.file_path)
        query = QUrlQuery()
        separator = self.separator.currentData()
        for name, value in (
            ('type', 'csv'),
            ('delimiter', '\\t' if separator == '\t' else separator),
            ('xField', self.longitude.currentText()),
            ('yField', self.latitude.currentText()),
            ('decimalPoint', self.decimal.currentData()),
            ('crs', self.projection.crs().authid()),
            ('detectTypes', 'yes'),
        ):
            query.addQueryItem(name, value)
        url.setQuery(query)
        name = os.path.splitext(os.path.basename(self.file_path))[0]
        layer = QgsVectorLayer(bytes(url.toEncoded()).decode(), name, 'delimitedtext')
        if not layer.isValid() or layer.featureCount() == 0:
            message(
                self,
                "Delimited text",
                "No point could be read. Check the separator, the decimal "
                "mark and the coordinate columns.",
            )
            return
        path = os.path.join(tempfile.mkdtemp(prefix='extractor_'), name + '.gpkg')
        options = QgsVectorFileWriter.SaveVectorOptions()
        options.driverName = 'GPKG'
        result = QgsVectorFileWriter.writeAsVectorFormatV3(
            layer, path, QgsProject.instance().transformContext(), options
        )
        if result[0] != QgsVectorFileWriter.WriterError.NoError:
            message(
                self, "Delimited text", "The points could not be converted: {}".format(result[1])
            )
            return
        QgsProject.instance().addMapLayer(layer)
        self.output_path = path
        self.accept()
