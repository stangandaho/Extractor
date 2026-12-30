# -*- coding: utf-8 -*-
"""Earth Engine REST API: search images and extract statistics."""

import json
import time
from urllib.parse import quote, urlencode

import pandas as pd

from ..extraction import ExtractionCancelled, ExtractionError
from . import expressions
from .auth import AuthError, Unreachable
from .network import NetworkError, http

API = 'https://earthengine.googleapis.com/v1/'
PUBLIC = 'projects/earthengine-public/assets/'
REGISTER_URL = 'https://code.earthengine.google.com/register'
RETRIES = 5
SLOW = 15  # seconds
MAX_SPLITS = 5
MAX_FEATURES = 500  # features per request
MAX_IMAGES = 50  # images per request
MAX_RESULTS = 20000  # statistics per request
MAX_FOUND = 100000  # images per search
MAX_CHARACTERS = 2000000  # GeoJSON per request


class Unusable(ExtractionError):
    """Error that stops the extraction."""


class TooHeavy(ExtractionError):
    """Request to split."""


def asset_name(asset):
    return asset if asset.startswith('projects/') else PUBLIC + asset


def asset_id(image):
    """Identifier that Image.load understands."""
    name = image.get('id') or image['name']
    return name[len(PUBLIC) :] if name.startswith(PUBLIC) else name


class EarthEngine:

    def __init__(self, account, project, request=http, sleep=time.sleep):
        self.account = account
        self.project = project.strip()
        self._request = request
        self._sleep = sleep

    def _call(self, method, path, fields, body=None, is_cancelled=lambda: False, feedback=None):
        url = API + quote(path, safe='/:') + '?' + urlencode({'fields': fields})
        payload = None if body is None else json.dumps(body).encode()
        renew, renewed = False, False
        for attempt in range(RETRIES):
            if is_cancelled():
                raise ExtractionCancelled()
            start = time.monotonic()
            try:
                headers = {
                    'Authorization': 'Bearer ' + self.account.access_token(renew),
                    'Content-Type': 'application/json',
                }
                renew = False
                start = time.monotonic()
                status, answer = self._request(method, url, payload, headers, feedback)
            except (NetworkError, Unreachable) as error:
                if is_cancelled():
                    raise ExtractionCancelled()
                if time.monotonic() - start >= SLOW:
                    raise TooHeavy("Earth Engine did not answer in time ({})".format(error))
                if attempt == RETRIES - 1:
                    raise Unusable("Earth Engine can not be reached: {}".format(error))
                self._wait(attempt, is_cancelled)
                continue
            if status == 200:
                return json.loads(answer.decode('utf-8'))
            message = self._message(status, answer)
            if status == 401 and not renewed:
                renew = renewed = True
            elif status in (429, 500, 502, 503) and attempt < RETRIES - 1:
                self._wait(attempt, is_cancelled)
            else:
                break
        lower = message.lower()
        if (
            status in (408, 413, 504)
            or 'memory' in lower
            or 'timed out' in lower
            or 'too large' in lower
        ):
            raise TooHeavy(message)
        if status == 403:
            message += (
                "\n\nThe project must be registered for Earth Engine (free for noncommercial use):\n"
                + REGISTER_URL
            )
            raise Unusable(message)
        raise ExtractionError(message)

    def _wait(self, attempt, is_cancelled):
        for _ in range(2**attempt * 2):
            if is_cancelled():
                raise ExtractionCancelled()
            self._sleep(0.5)

    @staticmethod
    def _message(status, answer):
        try:
            return json.loads(answer.decode('utf-8'))['error']['message']
        except (ValueError, KeyError, TypeError):
            return "Earth Engine error (HTTP {})".format(status)

    def _path(self, method):
        if not self.project:
            raise ExtractionError(
                "Choose a Google Cloud project: Google Earth Engine > ... > Change project"
            )
        return 'projects/{}/{}'.format(self.project, method)

    def asset(self, asset):
        """Type and bands of an asset."""
        return self._call('GET', asset_name(asset), 'type,id,name,startTime,bands(id)')

    def images(self, collection, is_cancelled=lambda: False, feedback=None, **filters):
        """Images that match the filters."""
        body = {'expression': expressions.image_search(collection, **filters)}
        images = []
        while True:
            page = self._call(
                'POST',
                self._path('imageCollection:computeImages'),
                'images(id,name,startTime,properties,bands(id)),nextPageToken',
                body,
                is_cancelled,
                feedback,
            )
            images += page.get('images', [])
            if len(images) > MAX_FOUND:
                raise ExtractionError(
                    "More than {} images match. Choose a smaller area or a shorter "
                    "period.".format(MAX_FOUND)
                )
            if not page.get('nextPageToken'):
                return images
            body['pageToken'] = page['nextPageToken']

    def tiles(self, image, style, extent, scale, is_cancelled=lambda: False, feedback=None):
        """URL template of the map tiles."""
        bands, colors = style['bands'], {key: style[key] for key in style if key != 'bands'}
        if 'max' not in colors:
            answer = self._call(
                'POST',
                self._path('value:compute'),
                'result',
                {'expression': expressions.usual_values(image, bands, extent, scale)},
                is_cancelled,
                feedback,
            )
            values = answer.get('result') or {}
            low, high = ([values.get(band + end) for band in bands] for end in ('_p2', '_p98'))
            if None in low + high:
                raise ExtractionError("This image has no value in this area")
            colors['min'], colors['max'] = low, [b if b > a else a + 1 for a, b in zip(low, high)]
        answer = self._call(
            'POST',
            self._path('maps'),
            'name',
            {
                'expression': expressions.picture(image, bands, **colors),
                'fileFormat': 'AUTO_JPEG_PNG',
            },
            is_cancelled,
            feedback,
        )
        return API + answer['name'] + '/tiles/{z}/{x}/{y}'

    def _statistics(
        self, images, bands, features, reducers, scale, is_cancelled, feedback, splits=MAX_SPLITS
    ):
        """{result number: properties}, split if too heavy."""
        body = {
            'expression': expressions.zonal_statistics(images, bands, features, reducers, scale)
        }
        try:
            found = {}
            while True:
                page = self._call(
                    'POST',
                    self._path('table:computeFeatures'),
                    'features(properties),nextPageToken',
                    body,
                    is_cancelled,
                    feedback,
                )
                for feature in page.get('features', []):
                    properties = feature.get('properties', {})
                    found[int(properties[expressions.ID_PROPERTY])] = properties
                if not page.get('nextPageToken'):
                    return found
                body['pageToken'] = page['nextPageToken']
        except TooHeavy:
            if len(images) > 1 or len(features) == 1 or splits == 0:
                raise
            half = len(features) // 2
            found = self._statistics(
                images, bands, features[:half], reducers, scale, is_cancelled, feedback, splits - 1
            )
            found.update(
                self._statistics(
                    images,
                    bands,
                    features[half:],
                    reducers,
                    scale,
                    is_cancelled,
                    feedback,
                    splits - 1,
                )
            )
            return found

    def extract(
        self,
        images,
        bands,
        field,
        features,
        stats,
        scale,
        progress=None,
        is_cancelled=lambda: False,
        skipped=None,
        feedback=None,
    ):
        """Yield data frames of one or several images."""
        progress = progress or (lambda percent: None)
        skipped = skipped if skipped is not None else []
        known = expressions.POINT_REDUCER if stats == ['value'] else expressions.REDUCERS
        reducers = [known[name] for name in stats]
        chunks = list(split(features))
        reserved = ['source', 'date']
        while field in reserved or any(field == b or field.startswith(b + '_') for b in bands):
            field += '_field'
        results = len(features) * len(bands) * len(stats)
        most = (
            max(1, min(MAX_IMAGES, MAX_FEATURES // len(features), MAX_RESULTS // results))
            if features
            else 1
        )
        size, position = 1, 0
        while position < len(images):
            batch = images[position : position + size]
            start = time.monotonic()
            try:
                found = {}
                for part, chunk in enumerate(chunks):
                    found.update(
                        self._statistics(
                            [image for image, _ in batch],
                            bands,
                            chunk,
                            reducers,
                            scale,
                            is_cancelled,
                            feedback,
                        )
                    )
                    progress(
                        100.0 * (position + len(batch) * (part + 1) / len(chunks)) / len(images)
                    )
            except (AuthError, Unusable) as error:
                if position == len(skipped):
                    raise
                skipped.extend((image, str(error)) for image, _ in images[position:])
                return
            except ExtractionError as error:
                if len(batch) > 1:
                    size = len(batch) // 2
                    if isinstance(error, TooHeavy):
                        most = size
                    continue
                if len(images) == 1:
                    raise
                skipped.append((batch[0][0], str(error)))
                position += 1
                continue
            position += len(batch)
            if time.monotonic() - start < SLOW:
                size = min(size * 2, most)
            frames = []
            for i, (image, date) in enumerate(batch):
                columns = {
                    'source': image.split('/')[-1],
                    'date': date,
                    field: [key for key, _ in features],
                }
                for band in bands:
                    for name, (_, output) in zip(stats, reducers):
                        column = band if stats == ['value'] else band + '_' + name
                        columns[column] = pd.Series(
                            [
                                expressions.read_statistic(
                                    found.get(i * expressions.STEP + n, {}),
                                    band,
                                    output,
                                    len(bands) == 1,
                                    len(reducers) == 1,
                                )
                                for n in range(len(features))
                            ],
                            dtype=float,
                        )
                frames.append(pd.DataFrame(columns))
            yield pd.concat(frames, ignore_index=True) if len(frames) > 1 else frames[0]
        if images and len(skipped) == len(images):
            raise ExtractionError(
                "No image could be used. First problem: {}: {}".format(*skipped[0])
            )


def split(features):
    """Numbered features, grouped by request."""
    chunk, size = [], 0
    for number, (_, shape) in enumerate(features):
        length = len(json.dumps(shape))
        if chunk and (len(chunk) >= MAX_FEATURES or size + length > MAX_CHARACTERS):
            yield chunk
            chunk, size = [], 0
        chunk.append((number, shape))
        size += length
    if chunk:
        yield chunk
