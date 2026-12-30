# -*- coding: utf-8 -*-
"""Google Earth Engine options of the main window."""

import json
from urllib.parse import quote

from qgis.core import (
    QgsApplication,
    QgsCoordinateReferenceSystem,
    QgsCoordinateTransform,
    QgsCsException,
    QgsProject,
    QgsRasterLayer,
    QgsRectangle,
    QgsSettings,
    QgsVectorLayer,
    QgsVectorLayerFeatureSource,
    QgsWkbTypes,
)
from qgis.gui import QgsCheckableComboBox
from qgis.PyQt.QtCore import QDate, Qt, QUrl, pyqtSignal
from qgis.PyQt.QtGui import QDesktopServices
from qgis.PyQt.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QDateEdit,
    QDoubleSpinBox,
    QFormLayout,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QPushButton,
    QSpinBox,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from ..DialogMessage import message
from ..extraction import ExtractionCancelled, ExtractionError
from ..tasks import WorkTask, store_frames
from . import auth, catalog
from .client import EarthEngine, asset_id
from .network import http

SETTINGS = 'Extractor/gee/'
LOGIN_SETTING = 'extractor_gee_login'
HELP_URL = 'https://github.com/stangandaho/Extractor/blob/main/docs/earth-engine.md'
MAX_DATASETS = 100
DATA = Qt.ItemDataRole.UserRole
CHECKED, UNCHECKED = Qt.CheckState.Checked, Qt.CheckState.Unchecked


class EarthEnginePanel(QWidget):
    busy_changed = pyqtSignal(bool)

    def __init__(self, parent=None, canvas=None):
        super().__init__(parent)
        self.canvas = canvas
        self.settings = QgsSettings()
        self.account = auth.Account()
        self.project = self.settings.value(SETTINGS + 'project', '', type=str)
        self.attempt = None
        self.task = None
        self.multiple = True
        self.dataset = None
        self.details = None
        self.vector = ''
        self.searched = None  # 'vector' or 'map'
        self.datasets = catalog.load()

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self._connect_box())
        layout.addWidget(self._account_row())
        layout.addWidget(self._dataset_box())
        layout.addWidget(self._image_box())
        row = QHBoxLayout()
        self.status = QLabel()
        self.status.setWordWrap(True)
        self.cancel_button = QPushButton("Cancel")
        self.cancel_button.clicked.connect(self.cancel)
        row.addWidget(self.status, 1)
        row.addWidget(self.cancel_button)
        layout.addLayout(row)
        for button in self.findChildren(QPushButton):
            button.setAutoDefault(False)

        self.restore_account()
        self.search()
        self.set_busy(None)
        self.show_dataset()

    def _connect_box(self):
        self.connect_box = QWidget()
        column = QVBoxLayout(self.connect_box)
        column.setContentsMargins(0, 0, 0, 0)
        self.connect_label = QLabel("Generate a token in your browser, then paste the code.")
        self.connect_label.setWordWrap(True)
        self.connect_button = QPushButton("Connect to Google")
        self.connect_button.clicked.connect(self.connect_google)
        self.saved_button = QPushButton("Use the Earth Engine login of this computer")
        self.saved_button.clicked.connect(self.use_saved_login)
        self.code = QLineEdit()
        self.code.setPlaceholderText("Paste the code here")
        self.code.textEdited.connect(self.code_edited)
        self.code.returnPressed.connect(self.submit_code)
        for widget in (self.connect_label, self.connect_button, self.saved_button, self.code):
            column.addWidget(widget)
        return self.connect_box

    def _account_row(self):
        self.account_row = QWidget()
        row = QHBoxLayout(self.account_row)
        row.setContentsMargins(0, 0, 0, 0)
        self.account_label = QLabel()
        menu = QMenu(self)
        menu.addAction("Change project...", self.change_project)
        menu.addAction("Help", lambda: QDesktopServices.openUrl(QUrl(HELP_URL)))
        menu.addSeparator()
        menu.addAction("Disconnect", self.disconnect_google)
        self.menu_button = QToolButton()
        self.menu_button.setText("...")
        self.menu_button.setToolTip("Account and project")
        self.menu_button.setMenu(menu)
        self.menu_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        row.addWidget(self.account_label, 1)
        row.addWidget(self.menu_button)
        return self.account_row

    def _dataset_box(self):
        self.dataset_box = QWidget()
        column = QVBoxLayout(self.dataset_box)
        column.setContentsMargins(0, 0, 0, 0)
        self.query = QLineEdit()
        self.query.setPlaceholderText("Search images: sentinel-2, ndvi, rainfall, elevation...")
        self.query.setClearButtonEnabled(True)
        self.query.textChanged.connect(self.search)
        self.query.returnPressed.connect(self.use_asset_id)
        self.dataset_list = QListWidget()
        self.dataset_list.setFixedHeight(190)
        self.dataset_list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.dataset_list.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.dataset_list.itemClicked.connect(self.choose_dataset)
        self.dataset_list.itemActivated.connect(self.choose_dataset)
        self.dataset_count = QLabel()
        self.dataset_count.setWordWrap(True)
        for widget in (self.query, self.dataset_list, self.dataset_count):
            column.addWidget(widget)
        return self.dataset_box

    def _image_box(self):
        self.image_box = QWidget()
        column = QVBoxLayout(self.image_box)
        column.setContentsMargins(0, 0, 0, 0)
        row = QHBoxLayout()
        self.dataset_label = QLabel()
        self.dataset_label.setWordWrap(True)
        change = QPushButton("Change")
        change.clicked.connect(self.change_dataset)
        row.addWidget(self.dataset_label, 1)
        row.addWidget(change)
        column.addLayout(row)

        form = QFormLayout()
        self.bands = QgsCheckableComboBox()
        self.bands.setDefaultText("Choose the bands")
        self.bands.checkedItemsChanged.connect(self.bands_changed)
        self.scale = QDoubleSpinBox()
        self.scale.setRange(0.1, 200000)
        self.scale.setDecimals(1)
        self.scale.setValue(30)
        self.scale.setSuffix(" m")
        self.all_bands = QCheckBox("All")
        self.all_bands.clicked.connect(self.toggle_bands)
        row = QHBoxLayout()
        row.addWidget(self.bands, 1)
        row.addWidget(self.all_bands)
        form.addRow("Bands:", row)
        form.addRow("Resolution:", self.scale)
        column.addLayout(form)

        self.filters = QWidget()
        inner = QVBoxLayout(self.filters)
        inner.setContentsMargins(0, 0, 0, 0)
        row = QHBoxLayout()
        self.start_date, self.end_date = QDateEdit(), QDateEdit()
        today = QDate.currentDate()
        for edit, date in ((self.start_date, today.addMonths(-3)), (self.end_date, today)):
            edit.setDisplayFormat('yyyy-MM-dd')
            edit.setCalendarPopup(True)
            edit.setDate(date)
            edit.dateChanged.connect(self.forget_images)
        self.cloud_label = QLabel("Clouds up to")
        self.cloud = QSpinBox()
        self.cloud.setRange(0, 100)
        self.cloud.setValue(20)
        self.cloud.setSuffix(" %")
        self.cloud.valueChanged.connect(self.forget_images)
        for widget in (QLabel("From"), self.start_date, QLabel("to"), self.end_date):
            row.addWidget(widget)
        row.addStretch()
        inner.addLayout(row)
        row = QHBoxLayout()
        self.find_button = QPushButton("Find images")
        self.find_button.clicked.connect(self.find_images)
        row.addWidget(self.cloud_label)
        row.addWidget(self.cloud)
        row.addStretch()
        row.addWidget(self.find_button)
        inner.addLayout(row)
        self.images = QListWidget()
        self.images.setFixedHeight(170)
        self.images.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.images.setUniformItemSizes(True)
        self.images.itemChanged.connect(self.count_images)
        self.images.itemSelectionChanged.connect(self.count_images)
        inner.addWidget(self.images)
        row = QHBoxLayout()
        self.image_count = QLabel()
        self.image_count.setWordWrap(True)
        self.toggle_button = QPushButton("Uncheck all")
        self.toggle_button.clicked.connect(self.toggle_images)
        row.addWidget(self.image_count, 1)
        row.addWidget(self.toggle_button)
        inner.addLayout(row)
        column.addWidget(self.filters)
        return self.image_box

    def set_multiple(self, multiple):
        """Choose one image or several."""
        self.multiple = multiple
        self.forget_images()

    def set_vector(self, path):
        if path != self.vector:
            self.vector = path
            if self.searched != 'map':
                self.forget_images()

    def run(self, text, work, done):
        """Run work(task), then done(result)."""
        self.task = WorkTask("Extractor: " + text, work)
        self.task.succeeded.connect(lambda result: (self.set_busy(None), done(result)))
        self.task.failed.connect(self.task_failed)
        self.task.cancelled.connect(lambda: self.set_busy(None))
        self.set_busy(text)
        QgsApplication.taskManager().addTask(self.task)

    def task_failed(self, error):
        self.set_busy(None)
        self.update_account()
        message(self, "Google Earth Engine", error)

    def set_busy(self, text):
        if text is None:
            self.task = None
        self.status.setText(text or '')
        self.status.setVisible(bool(text))
        self.cancel_button.setVisible(text is not None)
        for widget in (self.connect_box, self.account_row, self.dataset_box, self.image_box):
            widget.setEnabled(text is None)
        self.busy_changed.emit(text is not None)

    def cancel(self):
        if self.task is not None:
            self.task.cancel()

    def shutdown(self):
        self.cancel()

    def restore_account(self):
        manager = QgsApplication.authManager()
        if manager.existsAuthSetting(LOGIN_SETTING):
            try:  # may ask the master password of QGIS
                saved = json.loads(str(manager.authSetting(LOGIN_SETTING, '', True)))
                self.account = auth.Account(
                    saved['client_id'],
                    saved['client_secret'],
                    saved['refresh_token'],
                    saved.get('email', ''),
                )
                self.account.shared = bool(saved.get('shared'))
            except (ValueError, KeyError, TypeError):
                pass
        self.update_account()

    def update_account(self):
        connected, waiting = self.account.connected, self.attempt is not None
        self.connect_box.setVisible(not connected)
        self.account_row.setVisible(connected)
        self.dataset_box.setVisible(connected and self.dataset is None)
        self.image_box.setVisible(connected and self.dataset is not None)
        self.account_label.setText(
            "Connected to Google"
            + (" as <b>{}</b>".format(self.account.email) if self.account.email else '')
        )
        self.account_label.setToolTip("Project: {}".format(self.project))
        self.code.setVisible(waiting)
        self.saved_button.setVisible(
            not connected and not waiting and auth.saved_login() is not None
        )
        self.connect_button.setText(
            "Open the Google page again" if waiting else "Connect to Google"
        )
        self.connect_label.setVisible(waiting)

    def connect_google(self):
        try:
            client = auth.read_client(auth.BUNDLED_CLIENT)
        except auth.AuthError:
            client = None
        if client:
            self.connect_with_browser(*client)
            return
        self.attempt = auth.NotebookSignIn()
        self.code.clear()
        self.update_account()
        self.open_browser(self.attempt.url)
        self.code.setFocus()

    def open_browser(self, url):
        if not QDesktopServices.openUrl(QUrl.fromEncoded(url.encode())):
            self.cancel()
            message(
                self,
                "Google",
                "The browser can not be opened. Open this address yourself:\n\n" + url,
            )

    def connect_with_browser(self, client_id, secret):
        """Sign in with the client of the plugin."""
        account = auth.Account(client_id, secret)
        account.project = ''
        try:
            attempt = auth.SignIn(client_id)
        except OSError as error:
            message(self, "Google", "The answer of Google can not be received: {}".format(error))
            return

        def work(task):
            account.finish(attempt, attempt.wait(task.isCanceled))
            return account

        self.run("Continue in your browser...", work, self.connected)
        self.open_browser(attempt.url)

    def code_edited(self, text):
        if len(text.strip()) > 20 and text.strip() == QgsApplication.clipboard().text().strip():
            self.submit_code()

    def submit_code(self):
        code, attempt = self.code.text().strip(), self.attempt
        if code and attempt is not None and self.task is None:
            self.code.clear()
            self.run("Connecting...", lambda task: attempt.finish(code), self.connected)

    def use_saved_login(self):
        account = auth.saved_login()

        def work(task):
            account.access_token()
            return account

        self.run("Connecting...", work, self.connected)

    def connected(self, account):
        self.account, self.attempt = account, None
        if account.project:
            self.set_project(account.project)
        self.update_account()
        manager = QgsApplication.authManager()
        if not manager.storeAuthSetting(
            LOGIN_SETTING,
            json.dumps(
                {
                    'client_id': account.client_id,
                    'client_secret': account.client_secret,
                    'refresh_token': account.refresh_token,
                    'email': account.email,
                    'shared': account.shared,
                }
            ),
            True,
        ):
            self.status.setText(
                "Connected until QGIS is closed: its authentication database is locked"
            )
            self.status.setVisible(True)
        if not self.project:
            self.change_project()
        self.window().raise_()

    def disconnect_google(self):
        shared, token = self.account.shared, self.account.sign_out()
        self.attempt = None
        QgsApplication.authManager().removeAuthSetting(LOGIN_SETTING)
        self.set_project('')
        self.update_account()
        if token and not shared:
            self.run("Disconnecting...", lambda task: auth.revoke(token), lambda ok: None)

    def set_project(self, project):
        self.project = project
        self.settings.setValue(SETTINGS + 'project', project)
        self.account_label.setToolTip("Project: {}".format(project))

    def change_project(self):
        project, ok = QInputDialog.getText(
            self,
            "Google Cloud project",
            "ID of a project registered for Earth Engine:",
            QLineEdit.EchoMode.Normal,
            self.project,
        )
        if ok and project.strip():
            self.set_project(project.strip())

    def search(self):
        text = self.query.text()
        found = catalog.search(self.datasets, text)
        self.dataset_list.clear()
        for dataset in found[:MAX_DATASETS]:
            kind = (
                "one image"
                if dataset['type'] == 'image'
                else "{} to {}".format(dataset['start'][:4], dataset['end'][:4] or "now")
            )
            title = dataset['title']
            if dataset['deprecated'] and 'deprecated' not in title.lower():
                title += ' [deprecated]'
            item = QListWidgetItem("{}\n{} ({})".format(title, dataset['id'], kind))
            item.setToolTip(title)
            item.setData(DATA, dataset)
            self.dataset_list.addItem(item)
        if not text.strip():
            count = ''
        elif not found:
            count = "Nothing found. If this is an asset ID, press Enter to use it."
        else:
            count = "{} datasets".format(len(found))
        self.dataset_count.setText(count)

    def choose_dataset(self, item):
        if self.task is not None:
            return
        dataset = item.data(DATA)

        def work(task):
            status, body = http('GET', dataset['url'], feedback=task.feedback)
            if status != 200:
                raise ExtractionError(
                    "The description of the dataset is not available (HTTP {})".format(status)
                )
            return catalog.details(json.loads(body.decode('utf-8')))

        self.run(
            "Reading the dataset...", work, lambda details: self.show_dataset(dataset, details)
        )

    def use_asset_id(self):
        """Use an asset out of the public catalog."""
        asset = self.query.text().strip()
        if self.dataset_list.count() or '/' not in asset or self.task is not None:
            return
        engine = EarthEngine(self.account, self.project)

        def done(info):
            kinds = {'IMAGE': 'image', 'IMAGE_COLLECTION': 'image_collection'}
            if info.get('type') not in kinds:
                message(self, "Asset", "This asset is not an image or an image collection")
                return
            self.show_dataset(
                {'id': asset, 'title': asset, 'type': kinds[info['type']]},
                {'bands': catalog.bands_of_image(info), 'cloud': None},
            )

        self.run("Reading the asset...", lambda task: engine.asset(asset), done)

    def change_dataset(self):
        self.show_dataset()
        self.query.setFocus()

    def show_dataset(self, dataset=None, details=None):
        """Show the options of a dataset, or the list."""
        self.dataset, self.details = dataset, details
        self.forget_images()
        self.update_account()
        if dataset is None:
            return
        self.dataset_label.setText("<b>{}</b><br>{}".format(dataset['title'], dataset['id']))
        self.set_bands(details['bands'])
        self.filters.setVisible(dataset['type'] == 'image_collection')
        for widget in (self.cloud, self.cloud_label):
            widget.setVisible(bool(details['cloud']))
        last = QDate.fromString(dataset.get('end') or '', 'yyyy-MM-dd')
        if last.isValid() and last < self.start_date.date():
            self.start_date.setDate(last.addMonths(-3))
            self.end_date.setDate(last)

    def set_bands(self, bands):
        self.details['bands'] = bands
        self.bands.clear()
        for band in bands:
            self.bands.addItemWithCheckState(band['name'], UNCHECKED)
            hint = band['description']
            if band['scale'] or band['offset']:
                hint += "\nReal value = extracted value x {} + {}".format(
                    band['scale'] or 1, band['offset'] or 0
                )
            self.bands.setItemData(
                self.bands.count() - 1, hint.strip(), Qt.ItemDataRole.ToolTipRole
            )
        self.all_bands.setVisible(len(bands) > 1)
        self.bands_changed()
        if len(bands) == 1:
            self.bands.setCheckedItems([bands[0]['name']])

    def checked_bands(self):
        checked = set(self.bands.checkedItems())
        return [
            self.bands.itemText(i)
            for i in range(self.bands.count())
            if self.bands.itemText(i) in checked
        ]

    def toggle_bands(self, *_):
        """Check or uncheck all bands."""
        if len(self.checked_bands()) == self.bands.count():
            self.bands.deselectAllOptions()
        else:
            self.bands.selectAllOptions()
        self.bands_changed()

    def bands_changed(self, *_):
        checked = self.bands.checkedItems()
        self.all_bands.setCheckState(
            UNCHECKED
            if not checked
            else CHECKED if len(checked) == self.bands.count() else Qt.CheckState.PartiallyChecked
        )
        sizes = [
            band['resolution']
            for band in (self.details or {}).get('bands', [])
            if band['name'] in checked and band['resolution']
        ]
        if sizes:
            self.scale.setValue(min(sizes))

    def forget_images(self, *_):
        self.searched = None
        self.images.clear()
        self.images.setVisible(False)
        self.toggle_button.setVisible(False)
        self.image_count.clear()

    def image_filters(self, layer=None):
        """Arguments of EarthEngine.images, or None."""
        if self.start_date.date() > self.end_date.date():
            message(self, "Dates", "The first date must be before the last one")
            return None
        extent = self.area(layer)
        if extent is None:
            return None
        filters = {
            'start': self.start_date.date().toString('yyyy-MM-dd'),
            'end': self.end_date.date().addDays(1).toString('yyyy-MM-dd'),  # end excluded
            'extent': extent,
        }
        if self.details['cloud'] and self.cloud.value() < 100:
            filters['cloud'] = (self.details['cloud'], self.cloud.value())
        return filters

    def area(self, layer=None):
        """(west, south, east, north), or None."""
        try:
            extent = (
                self.map_extent()
                if layer is None
                else _to_degrees(layer.crs()).transformBoundingBox(layer.extent())
            )
        except QgsCsException:
            message(self, "Vector", "The vector can not be converted to longitude and latitude")
            return None
        return extent.xMinimum(), extent.yMinimum(), extent.xMaximum(), extent.yMaximum()

    def map_extent(self):
        """Map view in degrees, or the whole world."""
        world = QgsRectangle(-180, -90, 180, 90)
        if self.canvas is None:
            return world
        try:
            view = _to_degrees(self.canvas.mapSettings().destinationCrs()).transformBoundingBox(
                self.canvas.extent()
            )
        except QgsCsException:
            return world
        view = view.intersect(world) if view.isFinite() else world
        return world if view.isEmpty() else view

    def open_vector(self):
        """Layer of the vector file, or None."""
        if not self.vector:
            message(self, "Vector not provided", "Choose a vector file to extract with")
            return None
        layer = QgsVectorLayer(self.vector, 'vector', 'ogr')
        if not layer.isValid():
            message(self, "Vector", "The vector file can not be opened")
        elif not layer.crs().isValid():
            message(self, "Vector", "The vector file has no coordinate reference system (CRS)")
        else:
            return layer
        return None

    def find_images(self):
        layer = self.open_vector() if self.vector else None
        if self.vector and layer is None:
            return
        filters, area = self.image_filters(layer), 'vector' if self.vector else 'map'
        if filters is None:
            return
        engine, collection = EarthEngine(self.account, self.project), self.dataset['id']
        self.run(
            "Searching images...",
            lambda task: engine.images(
                collection, is_cancelled=task.isCanceled, feedback=task.feedback, **filters
            ),
            lambda images: self.show_images(images, area),
        )

    def show_images(self, images, area='vector'):
        self.forget_images()
        if not images:
            self.image_count.setText("No image matches. Try a longer period or more clouds.")
            return
        if not self.details['bands']:
            self.set_bands(catalog.bands_of_image(images[0]))
        self.images.blockSignals(True)
        for image in images:
            identifier, date = asset_id(image), _date(image)
            clouds = (
                image.get('properties', {}).get(self.details['cloud'])
                if self.details['cloud']
                else None
            )
            text = "{}   {}".format(date, identifier.split('/')[-1])
            if clouds is not None:
                text = "{}   {:.0f}% clouds   {}".format(
                    date, float(clouds), identifier.split('/')[-1]
                )
            item = QListWidgetItem(text)
            item.setData(DATA, (identifier, date))
            item.setToolTip(identifier)
            if self.multiple:
                item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                item.setCheckState(CHECKED)
            self.images.addItem(item)
        self.images.blockSignals(False)
        self.searched = area
        self.images.setVisible(True)
        self.toggle_button.setVisible(self.multiple)
        self.count_images()

    def chosen_images(self):
        items = (
            [
                self.images.item(i)
                for i in range(self.images.count())
                if self.images.item(i).checkState() == CHECKED
            ]
            if self.multiple
            else self.images.selectedItems()
        )
        return [tuple(item.data(DATA)) for item in items]

    def count_images(self, *_):
        if not self.searched:
            return
        chosen = len(self.chosen_images())
        if self.multiple:
            text = "{} of {} images checked".format(chosen, self.images.count())
        else:
            text = (
                "1 image chosen" if chosen else "{} images: choose one".format(self.images.count())
            )
        self.image_count.setText(text)
        self.toggle_button.setText("Uncheck all" if chosen else "Check all")

    def toggle_images(self):
        state = UNCHECKED if self.chosen_images() else CHECKED
        self.images.blockSignals(True)
        for i in range(self.images.count()):
            self.images.item(i).setCheckState(state)
        self.images.blockSignals(False)
        self.count_images()

    def show_image(self, done):
        """Pass the highlighted or first checked image to done."""
        if not self.ready():
            return
        if self.dataset['type'] == 'image':
            image = self.dataset['id']
        else:
            images = [
                item.data(DATA) for item in self.images.selectedItems()
            ] or self.chosen_images()
            if not images:
                message(self, "Images", "Click Find images, then choose one in the list")
                return
            image = images[0][0]
        layer = self.open_vector() if self.vector else None
        if self.vector and layer is None:
            return
        area = self.area(layer)
        if area is None:
            return
        west, south, east, north = area
        area = (
            max(-180, west - 0.05),
            max(-90, south - 0.05),
            min(180, east + 0.05),
            min(90, north + 0.05),
        )
        engine, scale = EarthEngine(self.account, self.project), self.scale.value()
        style = catalog.style(self.details, self.checked_bands())
        name = ' '.join(dict.fromkeys((self.dataset['id'].split('/')[-1], image.split('/')[-1])))

        def add(url):
            done(
                QgsRasterLayer(
                    'type=xyz&zmin=0&zmax=24&url=' + quote(url, safe=':/{}'), name, 'wms'
                )
            )

        self.run(
            "Preparing the image...",
            lambda task: engine.tiles(image, style, area, scale, task.isCanceled, task.feedback),
            add,
        )

    def ready(self):
        if not self.account.connected:
            message(self, "Google Earth Engine", "Click Connect to Google first")
        elif self.dataset is None:
            message(self, "Dataset", "Choose a dataset in the list first")
        else:
            return True
        return False

    def extraction(self, family, field, stats):
        """Function for a WorkTask, or None."""
        if not self.ready():
            return None
        layer = self.open_vector()
        if layer is None:
            return None
        kind = QgsWkbTypes.geometryDisplayString(layer.geometryType())
        if kind != family:
            message(self, "Vector", "You must select a {} vector to extract".format(family.lower()))
            return None
        bands = self.checked_bands()
        filters, images = None, []
        if self.dataset['type'] == 'image':
            images = [(self.dataset['id'], '')]
        elif self.searched or not self.multiple:
            images = self.chosen_images()
            if not images:
                message(
                    self,
                    "Images",
                    (
                        "Check at least one image"
                        if self.multiple
                        else "Click Find images, then choose one in the list"
                    ),
                )
                return None
        else:
            filters = self.image_filters(layer)
            if filters is None:
                return None
        if not bands:
            message(self, "Bands", "Choose at least one band")
            return None
        engine, collection, scale = (
            EarthEngine(self.account, self.project),
            self.dataset['id'],
            self.scale.value(),
        )
        source, transform = QgsVectorLayerFeatureSource(layer), _to_degrees(layer.crs())

        def work(task):
            chosen = images
            if filters is not None:
                found = engine.images(
                    collection, is_cancelled=task.isCanceled, feedback=task.feedback, **filters
                )
                chosen = [(asset_id(image), _date(image)) for image in found]
                if not chosen:
                    raise ExtractionError("No image matches. Try a longer period or more clouds.")
            features = read_features(source, transform, field, task.isCanceled)
            skipped = []
            frames = engine.extract(
                chosen,
                bands,
                field or 'fid',
                features,
                stats or ['value'],
                scale,
                task.setProgress,
                task.isCanceled,
                skipped,
                task.feedback,
            )
            return store_frames(task, frames), skipped

        return work


def _date(image):
    return image.get('startTime', '')[:16].replace('T', ' ')


def _to_degrees(crs):
    return QgsCoordinateTransform(
        crs, QgsCoordinateReferenceSystem('EPSG:4326'), QgsProject.instance()
    )


def read_features(source, transform, field, is_cancelled=lambda: False):
    """[(field value, GeoJSON geometry in EPSG:4326)]"""
    features, index = [], source.fields().lookupField(field) if field else -1
    for feature in source.getFeatures():
        if is_cancelled():
            raise ExtractionCancelled()
        geometry = feature.geometry()
        if geometry.isNull() or geometry.isEmpty():
            continue
        try:
            geometry.transform(transform)
        except QgsCsException:
            raise ExtractionError(
                "Feature {} can not be converted to longitude and latitude".format(feature.id())
            )
        shape = geometry.get()
        shape.dropZValue()
        shape.dropMValue()
        key = feature.id() if index < 0 else feature.attribute(index)
        if not isinstance(key, (int, float, str)):
            if hasattr(key, 'toString'):
                key = key.toString(Qt.DateFormat.ISODate)
            else:
                key = str(key) if key else None
        features.append((key, json.loads(geometry.asJson(7))))
    if not features:
        raise ExtractionError("The layer has no geometry")
    return features
