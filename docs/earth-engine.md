# Google Earth Engine

## Connect

1. Choose **Google Earth Engine** and click **Connect to Google**.
2. In the browser, choose or create a Cloud project and click **Generate token**.
3. Google warns that the app is not verified. Click **Continue** and allow the access.
4. Copy the code and paste it in Extractor.

The project must be registered once for Earth Engine, free for noncommercial use: <https://code.earthengine.google.com/register>.

If the Earth Engine Python tools are already connected on the computer, **Use the Earth Engine login of this computer** replaces these steps.

| Problem | Solution |
| --- | --- |
| "Incompatible OAuth2 client configuration" | Choose or create another project. |
| The token can not be generated | You must be Owner, Editor or OAuth Config Editor of the project. |
| The project is not registered | Register it with the link above and try again. |
| Extractor asks to connect again | Google ends the connection after 7 days. Connect again. |

**... > Change project** selects another project for the computations.

## Extract

1. Choose the vector type, file and field.
2. Choose a dataset, or search the catalog. To use another asset, type its full ID and press Enter.
3. Check the bands, or **All**. The resolution follows the finest checked band.
4. Set the dates and the cloud cover.
5. Click **Find images**. Without a vector, the search uses the current map view.
   - **Single:** choose one image.
   - **Multiple:** uncheck the images to leave out. Without **Find images**, all matching images are used.
6. Choose the statistics for lines and polygons, and click **Extract**.

- Values are not scaled. The scale and offset of a band are in its tooltip.
- The cloud filter applies to whole images, not to pixels.
- For mean and sum, edge pixels are weighted by their covered area.
- A search is limited to 100,000 images.
- If the connection is lost, the images already extracted are kept.
- If a request is too heavy, increase the resolution value or simplify the shapes.

## Show

**Show** adds the highlighted image, or the first checked one, to the map.

- With 1 or 3 checked bands, these bands are displayed. Otherwise, the default bands of the dataset are used.
- The layer is a picture without band values, and it expires after some hours.

## Privacy

Extractor only asks for read access to Earth Engine. The access is stored in the encrypted QGIS authentication database, and **... > Disconnect** removes it. Geometries are sent to Google for the computation, attributes are not.

## Maintenance

Update the dataset list before a release:

```bash
python3 scripts/update_catalog.py
```

To remove the code to paste, add a verified *Desktop app* OAuth client as `src/gee/oauth_client.json`.
