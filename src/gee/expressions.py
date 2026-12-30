# -*- coding: utf-8 -*-
"""Earth Engine expressions in the REST API format."""

# Statistic: (reducer, output name)
REDUCERS = {
    'min': ('min', 'min'),
    'max': ('max', 'max'),
    'mean': ('mean', 'mean'),
    'median': ('median', 'median'),
    'std': ('stdDev', 'stdDev'),
    'sum': ('sum', 'sum'),
    'majority': ('mode', 'mode'),
    'count': ('count', 'count'),
}
POINT_REDUCER = {'value': ('first', 'first')}
ID_PROPERTY = 'extractor_id'
STEP = 10000000


def constant(value):
    return {'constantValue': value}


def call(name, **arguments):
    return {'functionInvocationValue': {'functionName': name, 'arguments': arguments}}


def expression(node):
    return {'result': '0', 'values': {'0': node}}


def collection(nodes):
    return call('Collection', features={'arrayValue': {'values': nodes}})


def bbox(extent):
    west, south, east, north = extent
    return call(
        'GeometryConstructors.BBox',
        west=constant(west),
        south=constant(south),
        east=constant(east),
        north=constant(north),
    )


def geometry(geojson):
    """Geometry from GeoJSON in EPSG:4326, with straight (planar) edges."""
    kind = geojson['type']
    arguments = {'coordinates': constant(geojson['coordinates'])}
    if kind not in ('Point', 'MultiPoint'):
        arguments['geodesic'] = constant(False)
    if kind in ('Polygon', 'MultiPolygon'):
        arguments['evenOdd'] = constant(True)
    return call('GeometryConstructors.' + kind, **arguments)


def image_search(name, start=None, end=None, extent=None, cloud=None):
    """Images of a collection, oldest first."""
    node = call('ImageCollection.load', id=constant(name))
    filters = []
    if start and end:
        filters.append(
            call(
                'Filter.dateRangeContains',
                leftValue=call('DateRange', start=constant(start), end=constant(end)),
                rightField=constant('system:time_start'),
            )
        )
    if extent:
        filters.append(
            call(
                'Filter.intersects',
                leftField=constant('.all'),
                rightValue=call('Feature', geometry=bbox(extent)),
            )
        )
    if cloud:
        filters.append(
            call(
                'Filter.lessThanOrEquals',
                leftField=constant(cloud[0]),
                rightValue=constant(cloud[1]),
            )
        )
    for one in filters:
        node = call('Collection.filter', collection=node, filter=one)
    return expression(
        call(
            'Collection.limit',
            collection=node,
            key=constant('system:time_start'),
            ascending=constant(True),
        )
    )


def zonal_statistics(images, bands, features, reducers, scale):
    """Reduce images over features."""
    values = {str(i): geometry(shape) for i, (_, shape) in enumerate(features, 1)}
    reducer = call('Reducer.' + reducers[0][0])
    for name, _ in reducers[1:]:
        reducer = call(
            'Reducer.combine',
            reducer1=reducer,
            reducer2=call('Reducer.' + name),
            outputPrefix=constant(''),
            sharedInputs=constant(True),
        )
    results = []
    for position, image in enumerate(images):
        zones = collection(
            [
                call(
                    'Feature',
                    geometry={'valueReference': str(i)},
                    metadata=constant({ID_PROPERTY: position * STEP + number}),
                )
                for i, (number, _) in enumerate(features, 1)
            ]
        )
        results.append(
            call(
                'Image.reduceRegions',
                image=_bands(image, bands),
                collection=zones,
                reducer=reducer,
                scale=constant(scale),
                tileScale=constant(4),
            )
        )
    values['0'] = (
        results[0]
        if len(results) == 1
        else call('Collection.flatten', collection=collection(results))
    )
    return {'result': '0', 'values': values}


def _bands(image, bands):
    return call(
        'Image.select', input=call('Image.load', id=constant(image)), bandSelectors=constant(bands)
    )


def usual_values(image, bands, extent, scale):
    """Percentiles 2 and 98 of the bands in an area."""
    return expression(
        call(
            'Image.reduceRegion',
            image=_bands(image, bands),
            reducer=call('Reducer.percentile', percentiles=constant([2, 98])),
            geometry=bbox(extent),
            scale=constant(scale),
            bestEffort=constant(True),
            maxPixels=constant(1000000),
        )
    )


def picture(image, bands, **colors):
    """Image as RGB."""
    return expression(
        call(
            'Image.visualize',
            image=_bands(image, bands),
            **{name: constant(value) for name, value in colors.items()}
        )
    )


def read_statistic(properties, band, output, single_band, single_reducer):
    """Value of a statistic returned by reduceRegions."""
    names = [band + '_' + output]
    if single_band:
        names.append(output)
    if single_reducer:
        names.append(band)
    for name in names:
        if properties.get(name) is not None:
            return properties[name]
    return None
