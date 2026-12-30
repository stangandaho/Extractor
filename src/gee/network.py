# -*- coding: utf-8 -*-
"""HTTP requests with the QGIS network settings."""

from qgis.core import QgsBlockingNetworkRequest
from qgis.PyQt.QtCore import QByteArray, QUrl
from qgis.PyQt.QtNetwork import QNetworkRequest


class NetworkError(Exception):
    """No answer from the server."""


# Qt fails with "HTTP/2 protocol error" on long sessions
HTTP2 = getattr(QNetworkRequest.Attribute, 'Http2AllowedAttribute', None)


def http(method, url, body=None, headers=None, feedback=None):
    """Return (HTTP status, body)."""
    request = QNetworkRequest(QUrl(url))
    for name, value in (headers or {}).items():
        request.setRawHeader(name.encode(), value.encode())
    if HTTP2 is not None:
        request.setAttribute(HTTP2, False)
    blocking = QgsBlockingNetworkRequest()
    if method == 'POST':
        error = blocking.post(request, QByteArray(body or b''), True, feedback)
    else:
        error = blocking.get(request, True, feedback)
    reply = blocking.reply()
    status = reply.attribute(QNetworkRequest.Attribute.HttpStatusCodeAttribute)
    complete = error == QgsBlockingNetworkRequest.ErrorCode.NoError
    if not status or (int(status) == 200 and not complete):
        raise NetworkError(blocking.errorMessage() or "no answer from the server")
    return int(status), bytes(reply.content())
