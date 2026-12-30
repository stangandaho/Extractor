# Extractor

[![DOI](https://zenodo.org/badge/DOI/10.5281/zenodo.10152979.svg)](https://doi.org/10.5281/zenodo.10152979)

QGIS plugin that extracts raster values with points, lines or polygons, from one raster or a time series. Rasters can be local files or Google Earth Engine images.

<img src="docs/interface.png" alt="Extractor interface" width="700">

## Installation

Requires QGIS 3.20 or later (QGIS 4 included).

In QGIS, open **Plugins > Manage and Install Plugins**, search for `Extractor` and click **Install**. The plugin appears in the **Raster** menu and in the toolbar.

## Usage

1. Choose **Single** (one raster) or **Multiple** (a folder of rasters).
2. Choose **Locally** or **Google Earth Engine**.
3. Choose the vector type, the vector file and the field that identifies the features.
4. Choose the raster file or folder, and the band.
5. For lines and polygons, choose the statistics.
6. Click **Extract**, then **Save** to export the table as CSV or TXT.

**Show** adds the raster and the vector to the map.

| Vector | Single | Multiple |
| --- | --- | --- |
| None | All pixels | Not available |
| Point | Value at each point | Value at each point |
| Line, polygon | All pixels or statistics | Statistics |

- **Rasters:** GeoTIFF. Single also reads the other formats supported by GDAL.
- **Vectors:** Shapefile, GeoPackage, GeoJSON, KML, KMZ, and CSV or TXT for points.
- **Statistics:** min, max, mean, median, std, sum, minority, majority, count, unique, range, nodata, nan.

Nodata pixels are excluded from the statistics. Polygons use the pixels whose centre is inside, lines use every pixel they cross. The vector is reprojected to the CRS of the raster.

## Google Earth Engine

Search the Earth Engine catalog, filter the images by area, date and cloud cover, and extract their values without downloading them. A Google account and a Cloud project registered for Earth Engine are required. See the [guide](docs/earth-engine.md).

## Development

Run the tests from the repository folder, which must be named `Extractor`:

```bash
QT_QPA_PLATFORM=offscreen python3 -m unittest test.test_extraction test.test_gee test.test_dialogs test.test_resources test.test_init
```

Build the plugin ZIP from the last commit:

```bash
git archive --prefix=Extractor/ -o Extractor.zip HEAD
```

## Credits

- Icons: [SVG Repo](https://www.svgrepo.com/), GNU GPL license
- Font: [Montserrat](https://github.com/JulietaUla/Montserrat), [SIL Open Font License](fonts/OFL.txt)
- Dataset list: [Earth Engine Data Catalog](https://developers.google.com/earth-engine/datasets)
