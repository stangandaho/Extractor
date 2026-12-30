# -*- coding: utf-8 -*-
"""Search in the Earth Engine public catalog."""

import csv
import os

INDEX = os.path.join(os.path.dirname(__file__), 'datasets.csv')
CLOUD_PROPERTIES = (
    'CLOUDY_PIXEL_PERCENTAGE',
    'CLOUD_COVER',
    'CLOUD_COVERAGE',
    'CLOUD_COVER_PERCENTAGE',
    'CLOUD_COVERAGE_ASSESSMENT',
)

# Usual words -> words of the catalog
SYNONYMS = {
    'rain': 'precipitation',
    'rainfall': 'precipitation',
    'dem': 'elevation',
    'altitude': 'elevation',
    'trees': 'forest',
}


POPULAR = (
    'COPERNICUS/S2_SR_HARMONIZED',
    'LANDSAT/LC09/C02/T1_L2',
    'LANDSAT/LC08/C02/T1_L2',
    'MODIS/061/MOD13Q1',
    'UCSB-CHG/CHIRPS/DAILY',
    'ECMWF/ERA5_LAND/DAILY_AGGR',
    'USGS/SRTMGL1_003',
    'GOOGLE/DYNAMICWORLD/V1',
    'ESA/WorldCover/v200',
)


def load():
    with open(INDEX, encoding='utf-8', newline='') as source:
        return list(csv.DictReader(source))


def _has(text, word):
    return word in text or SYNONYMS.get(word, word) in text


def search(datasets, text):
    """Datasets that match the words, best first."""
    if not text.strip():
        known = {dataset['id']: dataset for dataset in datasets}
        return [known[name] for name in POPULAR if name in known]
    text = text.lower().replace('-', ' ').strip()
    words = [text] if '/' in text else text.split()
    pairs = [' '.join(pair) for pair in zip(words, words[1:])]
    found = []
    for dataset in datasets:
        title = (dataset['title'] + ' ' + dataset['id']).lower().replace('-', ' ')
        everything = title + ' ' + dataset['tags'].lower().replace('-', ' ')
        missing = sum(not _has(everything, word) for word in words)
        if missing == 0 or (missing == 1 and len(words) >= 3):
            score = sum(_has(title, word) for word in words) + 2 * sum(
                pair in title for pair in pairs
            )
            if words and not _has(everything, words[0]):
                score -= 3
            found.append((dataset['deprecated'], missing - score, dataset['title'], dataset))
    return [item[-1] for item in sorted(found, key=lambda item: item[:3])]


def _first(value):
    return (value[0] if value else None) if isinstance(value, list) else value


def details(stac):
    """Bands and cloud property from the STAC description of a dataset."""
    summaries = stac.get('summaries', {})
    default = _first(summaries.get('gsd'))
    bands = [
        {
            'name': band['name'],
            'description': band.get('description', '').split('\n')[0],
            'resolution': _first(band.get('gsd')) or default,
            'scale': band.get('gee:scale'),
            'offset': band.get('gee:offset'),
        }
        for band in summaries.get('eo:bands', [])
    ]
    properties = {item['name'] for item in summaries.get('gee:schema', [])}
    cloud = next((name for name in CLOUD_PROPERTIES if name in properties), None)
    return {
        'bands': bands,
        'cloud': cloud,
        'styles': _styles(summaries.get('gee:visualizations') or []),
    }


def _styles(visualizations):
    """Recommended bands and colors."""
    styles = []
    for item in visualizations:
        style = (item.get('image_visualization') or {}).get('band_vis') or {}
        if len(style.get('bands') or []) in (1, 3):
            styles.append(
                {
                    key: style[key]
                    for key in ('bands', 'min', 'max', 'gamma', 'palette')
                    if style.get(key)
                }
            )
    return styles


def style(details, checked):
    """Bands and colors to display."""
    styles = details.get('styles') or []
    if len(checked) in (1, 3):
        return next(
            (one for one in styles if set(one['bands']) == set(checked)), {'bands': checked}
        )
    if styles:
        return styles[0]
    return {'bands': (checked or [band['name'] for band in details['bands']])[:1]}


def bands_of_image(image):
    """Bands of an image from the API."""
    return [
        {'name': band['id'], 'description': '', 'resolution': None, 'scale': None, 'offset': None}
        for band in image.get('bands', [])
    ]
