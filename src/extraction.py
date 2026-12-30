# -*- coding: utf-8 -*-
"""Extraction engine."""

import math
import os

import numpy as np
import pandas as pd
from osgeo import gdal, ogr, osr

RASTER_EXTENSIONS = ('.tif', '.tiff')
STATS = (
    'min',
    'max',
    'mean',
    'median',
    'std',
    'sum',
    'minority',
    'majority',
    'count',
    'unique',
    'range',
    'nodata',
    'nan',
)
DISTRIBUTION_STATS = {'median', 'minority', 'majority', 'unique'}

BLOCK = 1024  # pixels
POINT_TILE = 256  # pixels
ROWS_PER_CHUNK = 250000

# The 'Memory' vector driver was merged into 'MEM' in GDAL 3.11
_MEMORY_DRIVER = 'MEM' if int(gdal.VersionInfo()) >= 3110000 else 'Memory'


class ExtractionError(Exception):
    """Problem to show to the user."""


class ExtractionCancelled(Exception):
    """The user cancelled the extraction."""


def list_rasters(folder):
    """Rasters of a folder, sorted by name."""
    return [
        os.path.join(folder, name)
        for name in sorted(os.listdir(folder))
        if name.lower().endswith(RASTER_EXTENSIONS)
    ]


def band_count(path):
    """Bands of a raster, or of the first readable raster of a folder."""
    try:
        paths = list_rasters(path) if os.path.isdir(path) else [path]
    except OSError:
        return 0
    gdal.PushErrorHandler('CPLQuietErrorHandler')
    try:
        for name in filter(None, paths):
            try:
                dataset = gdal.Open(name)
            except RuntimeError:
                continue
            if dataset is not None and dataset.RasterCount:
                return dataset.RasterCount
    finally:
        gdal.PopErrorHandler()
    return 0


def _traditional(srs):
    """Copy of srs in x, y order."""
    srs = srs.Clone()
    srs.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    return srs


class Raster:
    """One band of a raster, read by window."""

    def __init__(self, path, band=1):
        self.path = path
        self.name = os.path.splitext(os.path.basename(path))[0]
        try:
            self.ds = gdal.Open(path)
        except RuntimeError as error:
            raise ExtractionError("the raster can not be opened ({})".format(error))
        if self.ds is None:
            raise ExtractionError("the raster can not be opened")
        if self.ds.RasterCount == 0:
            raise ExtractionError(
                "the file contains no band (or several variables: "
                "export the one you need to GeoTIFF first)"
            )
        if band > self.ds.RasterCount:
            raise ExtractionError(
                "band {} does not exist, the raster has {} band(s)".format(
                    band, self.ds.RasterCount
                )
            )
        self.band = self.ds.GetRasterBand(band)
        self.cols, self.rows = self.ds.RasterXSize, self.ds.RasterYSize
        self.transform = self.ds.GetGeoTransform()
        self.inverse = gdal.InvGeoTransform(self.transform)
        if self.inverse is None:
            raise ExtractionError("the raster has no valid georeferencing")
        self.mask = None
        if self.band.GetMaskFlags() != gdal.GMF_ALL_VALID:
            self.mask = self.band.GetMaskBand()
        self.wkt = self.ds.GetProjection()

    def srs(self):
        if not self.wkt:
            raise ExtractionError("the raster has no coordinate reference system (CRS)")
        srs = osr.SpatialReference()
        srs.ImportFromWkt(self.wkt)
        return _traditional(srs)

    def read(self, col, row, width, height):
        """Values of a window and mask of valid pixels."""
        try:
            values = self.band.ReadAsArray(col, row, width, height)
            valid = None if self.mask is None else self.mask.ReadAsArray(col, row, width, height)
        except RuntimeError as error:
            raise ExtractionError("the raster can not be read ({})".format(error))
        if values is None or (self.mask is not None and valid is None):
            raise ExtractionError("the raster can not be read, the file may be damaged")
        valid = np.ones(values.shape, dtype=bool) if valid is None else valid != 0
        return values, valid

    def to_pixel(self, x, y):
        """Fractional column and row of map coordinates."""
        i = self.inverse
        return i[0] + x * i[1] + y * i[2], i[3] + x * i[4] + y * i[5]

    def pixel_centre(self, col, row):
        t = self.transform
        col, row = col + 0.5, row + 0.5
        return t[0] + col * t[1] + row * t[2], t[3] + col * t[4] + row * t[5]


_FAMILIES = {
    'Point': (ogr.wkbPoint, ogr.wkbMultiPoint),
    'Line': (ogr.wkbLineString, ogr.wkbMultiLineString),
    'Polygon': (ogr.wkbPolygon, ogr.wkbMultiPolygon),
}


class Vector:
    """Features of a vector file."""

    def __init__(self, path, field, family):
        try:
            ds = ogr.Open(path)
        except RuntimeError as error:
            raise ExtractionError("The vector file can not be opened ({})".format(error))
        layer = ds.GetLayer() if ds is not None else None
        if layer is None:
            raise ExtractionError("The vector file can not be opened")
        srs = layer.GetSpatialRef()
        if srs is None:
            raise ExtractionError("The vector file has no coordinate reference system (CRS)")
        self.srs = _traditional(srs)
        self.field = field or 'fid'
        self.features = []
        has_field = field and layer.GetLayerDefn().GetFieldIndex(field) >= 0
        for feature in layer:
            geometry = feature.GetGeometryRef()
            if geometry is None or geometry.IsEmpty():
                continue
            geometry = geometry.GetLinearGeometry()
            geometry.FlattenTo2D()
            if ogr.GT_Flatten(geometry.GetGeometryType()) not in _FAMILIES[family]:
                continue
            key = feature.GetField(field) if has_field else feature.GetFID()
            if isinstance(key, (list, bytearray)):
                key = str(key)  # must be hashable
            self.features.append((key, geometry))
        if not self.features:
            raise ExtractionError("You must select a {} vector to extract".format(family.lower()))
        self._cache = (None, None)

    def _transformer(self, raster):
        """Transformation to the raster CRS, None if identical."""
        target = raster.srs()
        if self.srs.IsSame(target):
            return None
        try:
            transformer = osr.CoordinateTransformation(self.srs, target)
        except RuntimeError:
            transformer = None
        if transformer is None or getattr(transformer, 'this', None) is None:
            raise ExtractionError(
                "the CRS of the vector can not be converted to the CRS of the raster"
            )
        return transformer

    def _cached(self, raster, build):
        if self._cache[0] != raster.wkt:
            self._cache = (raster.wkt, build(self._transformer(raster)))
        return self._cache[1]

    def groups(self, raster):
        """{field value: [geometries in the raster CRS]}, sorted by value."""

        def build(transformer):
            groups = {}
            for key, geometry in self.features:
                geometry = geometry.Clone()
                if transformer is not None:
                    try:
                        if geometry.Transform(transformer) != 0:
                            geometry = None
                    except RuntimeError:
                        geometry = None
                groups.setdefault(key, [])
                if geometry is not None:
                    groups[key].append(geometry)
            # None last
            return sorted(
                groups.items(),
                key=lambda item: (item[0] is None, 0 if item[0] is None else item[0]),
            )

        return self._cached(raster, build)

    def points(self, raster):
        """Field values and x, y arrays in the raster CRS."""

        def build(transformer):
            keys, xy = [], []
            for key, geometry in self.features:
                parts = (
                    [geometry.GetGeometryRef(i) for i in range(geometry.GetGeometryCount())]
                    if geometry.GetGeometryCount()
                    else [geometry]
                )
                for part in parts:
                    keys.append(key)
                    xy.append((part.GetX(), part.GetY()))
            if transformer is not None:
                moved = []
                for x, y in xy:
                    try:
                        moved.append(transformer.TransformPoint(x, y)[:2])
                    except RuntimeError:
                        moved.append((math.inf, math.inf))
                xy = moved
            xy = np.array(xy, dtype=float)
            return keys, xy[:, 0], xy[:, 1]

        return self._cached(raster, build)


class Accumulator:
    """Statistics of a zone, updated by block."""

    def __init__(self, stats):
        self.stats = stats
        self.distribution = bool(DISTRIBUTION_STATS.intersection(stats))
        self.count = self.nodata = self.nan = 0
        self.min, self.max = math.inf, -math.inf
        self.sum = self.mean = self.m2 = 0.0
        self.values = []
        self.counts = []

    def add(self, values, valid):
        self.nodata += int(values.size - np.count_nonzero(valid))
        values = values[valid]
        if values.dtype.kind == 'f':
            finite = np.isfinite(values)
            self.nan += int(values.size - np.count_nonzero(finite))
            values = values[finite]
        if values.size == 0:
            return
        numbers = values.astype(np.float64)
        n, mean = values.size, float(numbers.mean())
        # Chan et al. parallel variance
        total = self.count + n
        delta = mean - self.mean
        self.m2 += float(((numbers - mean) ** 2).sum()) + delta * delta * self.count * n / total
        self.mean += delta * n / total
        self.count = total
        self.sum += float(numbers.sum())
        self.min = min(self.min, float(numbers.min()))
        self.max = max(self.max, float(numbers.max()))
        if self.distribution:
            if values.dtype.kind == 'f':
                self.values.append(values)
                self.counts.append(None)
            else:
                # Integer rasters repeat few values: only keep them once
                unique, counts = np.unique(values, return_counts=True)
                self.values.append(unique)
                self.counts.append(counts)
                if len(self.values) > 16:
                    unique, counts = self._merge()
                    self.values, self.counts = [unique], [counts]

    def _merge(self):
        values = np.concatenate(self.values)
        if self.counts[0] is None:
            return np.unique(values, return_counts=True)
        unique, position = np.unique(values, return_inverse=True)
        counts = np.zeros(unique.size, dtype=np.int64)
        np.add.at(counts, position.ravel(), np.concatenate(self.counts))
        return unique, counts

    def result(self):
        out = {'count': self.count, 'nodata': self.nodata, 'nan': self.nan}
        empty = self.count == 0
        if empty:
            out.update({name: math.nan for name in STATS if name not in out})
            out['unique'] = 0
        else:
            out.update(
                min=self.min,
                max=self.max,
                mean=self.mean,
                sum=self.sum,
                range=self.max - self.min,
                std=math.sqrt(self.m2 / (self.count - 1)) if self.count > 1 else math.nan,
            )
            if self.distribution:
                unique, counts = self._merge()
                cumulative = np.cumsum(counts)
                low = unique[np.searchsorted(cumulative, (self.count - 1) // 2, side='right')]
                high = unique[np.searchsorted(cumulative, self.count // 2, side='right')]
                out.update(
                    median=(float(low) + float(high)) / 2,
                    unique=int(unique.size),
                    majority=unique[np.argmax(counts)].item(),
                    minority=unique[np.argmin(counts)].item(),
                )
        return [out[name] for name in self.stats]


def _mask(raster, geometry, col, row, width, height, all_touched):
    """Pixels of a window covered by a geometry."""
    t = raster.transform
    ds = gdal.GetDriverByName('MEM').Create('', width, height, 1, gdal.GDT_Byte)
    ds.SetGeoTransform(
        (t[0] + col * t[1] + row * t[2], t[1], t[2], t[3] + col * t[4] + row * t[5], t[4], t[5])
    )
    source = ogr.GetDriverByName(_MEMORY_DRIVER).CreateDataSource('')
    layer = source.CreateLayer('geometry')
    feature = ogr.Feature(layer.GetLayerDefn())
    feature.SetGeometry(geometry)
    layer.CreateFeature(feature)
    options = ['ALL_TOUCHED=TRUE'] if all_touched else []
    # Hides the "no CRS" warning
    gdal.PushErrorHandler('CPLQuietErrorHandler')
    try:
        status = gdal.RasterizeLayer(ds, [1], layer, burn_values=[1], options=options)
    except RuntimeError as error:
        raise ExtractionError("a geometry can not be rasterized ({})".format(error))
    finally:
        gdal.PopErrorHandler()
    if status != 0:
        raise ExtractionError("a geometry can not be rasterized")
    return ds.GetRasterBand(1).ReadAsArray() == 1


def _windows(raster, geometry):
    """Blocks of the raster that a geometry may cover."""
    xmin, xmax, ymin, ymax = geometry.GetEnvelope()
    if not all(math.isfinite(v) for v in (xmin, xmax, ymin, ymax)):
        return
    corners = [raster.to_pixel(x, y) for x in (xmin, xmax) for y in (ymin, ymax)]
    # One pixel of margin for ALL_TOUCHED
    col0 = max(0, math.floor(min(c[0] for c in corners)) - 1)
    col1 = min(raster.cols, math.ceil(max(c[0] for c in corners)) + 1)
    row0 = max(0, math.floor(min(c[1] for c in corners)) - 1)
    row1 = min(raster.rows, math.ceil(max(c[1] for c in corners)) + 1)
    for row in range(row0, row1, BLOCK):
        for col in range(col0, col1, BLOCK):
            yield col, row, min(BLOCK, col1 - col), min(BLOCK, row1 - row)


def _zone_blocks(raster, geometry, all_touched, check):
    for col, row, width, height in _windows(raster, geometry):
        check()
        mask = _mask(raster, geometry, col, row, width, height, all_touched)
        if not mask.any():
            continue
        values, valid = raster.read(col, row, width, height)
        rows, cols = np.nonzero(mask)
        yield cols + col, rows + row, values[mask], valid[mask]


def _label(field, reserved):
    """Field name, renamed if it is a result column."""
    while field in reserved:
        field += '_field'
    return field


def _frame(columns, source):
    if source is not None:
        columns = dict([('source', source)], **columns)
    return pd.DataFrame(columns)


def _extract_pixels(raster, source, check, progress):
    """Valid pixels of the raster."""
    lines = max(1, ROWS_PER_CHUNK // raster.cols)
    for row in range(0, raster.rows, lines):
        check()
        values, valid = raster.read(0, row, raster.cols, min(lines, raster.rows - row))
        if values.dtype.kind == 'f':
            valid = valid & np.isfinite(values)
        rows, cols = np.nonzero(valid)
        x, y = raster.pixel_centre(cols, rows + row)
        yield _frame({'longitude': x, 'latitude': y, 'value': values[valid]}, source)
        progress(min(1.0, (row + lines) / raster.rows))


def _extract_points(raster, vector, source, check, progress):
    keys, x, y = vector.points(raster)
    values = np.full(len(keys), np.nan)
    finite = np.isfinite(x) & np.isfinite(y)
    col, row = raster.to_pixel(np.where(finite, x, 0), np.where(finite, y, 0))
    col, row = np.floor(col), np.floor(row)
    inside = finite & (col >= 0) & (row >= 0) & (col < raster.cols) & (row < raster.rows)
    index = np.nonzero(inside)[0]
    if index.size:
        col, row = col[index].astype(np.int64), row[index].astype(np.int64)
        tile = (row // POINT_TILE) * (raster.cols // POINT_TILE + 1) + col // POINT_TILE
        order = np.argsort(tile, kind='stable')
        groups = np.split(order, np.nonzero(np.diff(tile[order]))[0] + 1)
        for number, group in enumerate(groups):
            check()
            c, r = col[group], row[group]
            c0, r0 = int(c.min()), int(r.min())
            block, valid = raster.read(c0, r0, int(c.max()) - c0 + 1, int(r.max()) - r0 + 1)
            picked = block[r - r0, c - c0].astype(np.float64)
            picked[~valid[r - r0, c - c0]] = np.nan
            values[index[group]] = picked
            progress((number + 1) / len(groups))
    label = _label(vector.field, ('source', 'longitude', 'latitude', 'value'))
    yield _frame({label: keys, 'longitude': x, 'latitude': y, 'value': values}, source)


def _extract_zones(raster, vector, all_touched, source, check, progress):
    label = _label(vector.field, ('source', 'longitude', 'latitude', 'value'))
    groups = vector.groups(raster)
    for number, (key, geometries) in enumerate(groups):
        for geometry in geometries:
            for cols, rows, values, valid in _zone_blocks(raster, geometry, all_touched, check):
                x, y = raster.pixel_centre(cols[valid], rows[valid])
                yield _frame(
                    {label: [key] * len(x), 'longitude': x, 'latitude': y, 'value': values[valid]},
                    source,
                )
        progress((number + 1) / len(groups))


def _extract_stats(raster, vector, all_touched, stats, source, check, progress):
    label = _label(vector.field, ('source',) + STATS)
    groups = vector.groups(raster)
    keys, lines = [], []
    for number, (key, geometries) in enumerate(groups):
        check()
        accumulator = Accumulator(stats)
        for geometry in geometries:
            for _, _, values, valid in _zone_blocks(raster, geometry, all_touched, check):
                accumulator.add(values, valid)
        keys.append(key)
        lines.append(accumulator.result())
        progress((number + 1) / len(groups))
    columns = {label: keys}
    for i, name in enumerate(stats):
        columns[name] = [line[i] for line in lines]
    yield _frame(columns, source)


def extract(
    rasters,
    vector_path=None,
    field=None,
    family=None,
    stats=None,
    band=1,
    multiple=False,
    progress=None,
    is_cancelled=None,
    skipped=None,
):
    """Yield the extracted values as data frames."""
    progress = progress or (lambda percent: None)
    is_cancelled = is_cancelled or (lambda: False)
    skipped = skipped if skipped is not None else []

    def check():
        if is_cancelled():
            raise ExtractionCancelled()

    vector = Vector(vector_path, field, family) if vector_path else None
    for number, path in enumerate(rasters):
        check()

        def step(fraction, number=number):
            progress(100.0 * (number + fraction) / len(rasters))

        try:
            raster = Raster(path, band)
            source = raster.name if multiple else None
            if vector is None:
                pieces = _extract_pixels(raster, source, check, step)
            elif family == 'Point':
                pieces = _extract_points(raster, vector, source, check, step)
            elif stats:
                pieces = _extract_stats(
                    raster, vector, family == 'Line', stats, source, check, step
                )
            else:
                pieces = _extract_zones(raster, vector, family == 'Line', source, check, step)
            for piece in pieces:
                yield piece
        except ExtractionError as error:
            if not multiple:
                raise
            skipped.append((os.path.basename(path), str(error)))
        step(1.0)
    if multiple and len(skipped) == len(rasters):
        raise ExtractionError("No raster could be used. First problem: {}: {}".format(*skipped[0]))
