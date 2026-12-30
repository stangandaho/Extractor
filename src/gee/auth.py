# -*- coding: utf-8 -*-
"""Google sign-in (OAuth 2.0 with PKCE)."""

import base64
import hashlib
import json
import os
import secrets
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, quote, urlencode, urlsplit

from .network import NetworkError, http

AUTH_URL = 'https://accounts.google.com/o/oauth2/v2/auth'
OAUTH_URL = 'https://oauth2.googleapis.com/token'
REVOKE_URL = 'https://oauth2.googleapis.com/revoke'
SCOPE = 'https://www.googleapis.com/auth/earthengine.readonly'
SCOPES = 'openid email ' + SCOPE
NOTEBOOK_URL = 'https://code.earthengine.google.com/client-auth'
SIGN_IN_TIMEOUT = 300
BUNDLED_CLIENT = os.path.join(os.path.dirname(__file__), 'oauth_client.json')


class AuthError(Exception):
    """Sign-in problem to show to the user."""


class Unreachable(AuthError):
    """Temporary connection failure."""


def read_client(path):
    """(client id, client secret) of a "Desktop app" OAuth client file."""
    try:
        with open(path, encoding='utf-8') as source:
            client = json.load(source)['installed']
        return client['client_id'], client.get('client_secret', '')
    except (OSError, ValueError, KeyError, TypeError):
        raise AuthError("This is not an OAuth client file of type \"Desktop app\"")


def _challenge(verifier):
    digest = hashlib.sha256(verifier.encode()).digest()
    return base64.urlsafe_b64encode(digest).decode().rstrip('=')


def _email(id_token):
    """Email in an ID token."""
    try:
        payload = id_token.split('.')[1]
        payload += '=' * (-len(payload) % 4)
        return json.loads(base64.urlsafe_b64decode(payload)).get('email', '')
    except (AttributeError, IndexError, ValueError):
        return ''


class SignIn:
    """Sign-in in the browser, answered on a local port."""

    def __init__(self, client_id):
        self.client_id = client_id
        self.verifier = secrets.token_urlsafe(64)
        self.state = secrets.token_urlsafe(24)
        self.answer = None
        attempt = self

        class Handler(BaseHTTPRequestHandler):
            timeout = 5

            def do_GET(self):
                query = {k: v[0] for k, v in parse_qs(urlsplit(self.path).query).items()}
                # Ignore anything that is not the answer to this attempt
                if not secrets.compare_digest(
                    query.get('state', '').encode(), attempt.state.encode()
                ):
                    self.send_error(404)
                    return
                attempt.answer = query
                message = (
                    "Extractor is connected. You can close this page and go back to QGIS."
                    if 'code' in query
                    else "The sign-in was not completed. You can close this page."
                )
                self.send_response(200)
                self.send_header('Content-Type', 'text/html; charset=utf-8')
                self.end_headers()
                self.wfile.write(
                    '<!doctype html><title>Extractor</title><p>{}</p>'.format(message).encode()
                )

            def log_message(self, *args):
                pass  # the URL holds the code

        self.server = HTTPServer(('127.0.0.1', 0), Handler)
        self.server.timeout = 0.5
        self.redirect = 'http://127.0.0.1:{}'.format(self.server.server_port)
        self.url = (
            AUTH_URL
            + '?'
            + urlencode(
                {
                    'client_id': client_id,
                    'redirect_uri': self.redirect,
                    'response_type': 'code',
                    'scope': SCOPES,
                    'state': self.state,
                    'access_type': 'offline',
                    'prompt': 'consent',
                    'code_challenge': _challenge(self.verifier),
                    'code_challenge_method': 'S256',
                }
            )
        )

    def wait(self, is_cancelled=lambda: False):
        """Wait for the browser and return the authorization code."""
        end = time.monotonic() + SIGN_IN_TIMEOUT
        try:
            while self.answer is None:
                if is_cancelled():
                    raise AuthError("Sign-in cancelled")
                if time.monotonic() > end:
                    raise AuthError("No answer from the browser, please try again")
                self.server.handle_request()
        finally:
            self.server.server_close()
        if 'code' not in self.answer:
            raise AuthError(
                "Google refused the sign-in ({})".format(self.answer.get('error', 'unknown reason'))
            )
        return self.answer['code']


class NotebookSignIn:
    """Sign in with the Notebook Authenticator of Earth Engine."""

    def __init__(self):
        self.request_id, self.token_verifier, self.client_verifier = (
            secrets.token_urlsafe(32) for _ in range(3)
        )
        self.url = (
            NOTEBOOK_URL
            + '?'
            + urlencode(
                {
                    'scopes': SCOPE,
                    'request_id': self.request_id,
                    'tc': _challenge(self.token_verifier),
                    'cc': _challenge(self.client_verifier),
                },
                quote_via=quote,
            )
        )

    def finish(self, code, request=http):
        body = json.dumps({'request_id': self.request_id, 'client_verifier': self.client_verifier})
        try:
            status, answer = request(
                'POST',
                NOTEBOOK_URL + '/fetch',
                body.encode(),
                {'Content-Type': 'application/json; charset=UTF-8'},
            )
        except NetworkError as error:
            raise AuthError("Google can not be reached: {}".format(error))
        try:
            client = json.loads(answer.decode('utf-8'))
            if client.get('error'):
                raise AuthError("Google refused the connection: {}".format(client['error']))
            account = Account(client['client_id'], client['client_secret'], request=request)
        except (ValueError, KeyError, AttributeError):
            raise AuthError(
                "Google did not recognize this connection (HTTP {}). Click Connect "
                "to start again.".format(status)
            )
        account.redeem(code, self.token_verifier, 'urn:ietf:wg:oauth:2.0:oob')
        return account


def saved_login():
    """Login of the Earth Engine Python tools, or None."""
    try:
        with open(
            os.path.expanduser('~/.config/earthengine/credentials'), encoding='utf-8'
        ) as source:
            saved = json.load(source)
        account = Account(
            saved['client_id'], saved.get('client_secret', ''), saved['refresh_token']
        )
        account.shared = True
        account.project = str(saved.get('project') or '') or account.project
        return account
    except (OSError, ValueError, KeyError, TypeError):
        return None


class Account:
    """Tokens of the connected Google account."""

    def __init__(
        self, client_id='', client_secret=None, refresh_token=None, email='', request=http
    ):
        self.client_id = client_id
        self.client_secret = client_secret
        self.refresh_token = refresh_token
        self.email = email
        self.shared = False  # do not revoke
        # A client ID starts with its project number
        number = client_id.split('-')[0]
        self.project = number if number.isdigit() else ''
        self._request = request
        self._access_token = None
        self._expires = 0

    @property
    def connected(self):
        return bool(self.refresh_token)

    def _token(self, **fields):
        fields.update(client_id=self.client_id, client_secret=self.client_secret or '')
        try:
            status, body = self._request(
                'POST',
                OAUTH_URL,
                urlencode(fields).encode(),
                {'Content-Type': 'application/x-www-form-urlencoded'},
            )
        except NetworkError as error:
            raise Unreachable("Google can not be reached: {}".format(error))
        try:
            answer = json.loads(body.decode('utf-8'))
        except ValueError:
            answer = {}
        if status != 200:
            if answer.get('error') == 'invalid_grant' and 'code' in fields:
                raise AuthError(
                    "This code is not valid, or was already used. Click Connect to start again."
                )
            if answer.get('error') == 'invalid_grant':
                self.refresh_token = None
                raise AuthError("Your Google session has expired, please connect again")
            raise AuthError(
                "Google sign-in failed: {}".format(
                    answer.get('error_description')
                    or answer.get('error')
                    or 'HTTP {}'.format(status)
                )
            )
        self._access_token = answer['access_token']
        self._expires = time.time() + int(answer.get('expires_in', 3600))
        return answer

    def finish(self, sign_in, code):
        self.redeem(code, sign_in.verifier, sign_in.redirect)

    def redeem(self, code, verifier, redirect):
        answer = self._token(
            grant_type='authorization_code',
            code=code.strip(),
            code_verifier=verifier,
            redirect_uri=redirect,
        )
        self.refresh_token = answer.get('refresh_token')
        if not self.refresh_token:
            raise AuthError("Google did not return a lasting access, please try again")
        self.email = _email(answer.get('id_token'))

    def access_token(self, renew=False):
        if not self.refresh_token:
            raise AuthError("Connect your Google account first")
        if renew or time.time() > self._expires - 60:
            self._token(grant_type='refresh_token', refresh_token=self.refresh_token)
        return self._access_token

    def sign_out(self):
        token, self.refresh_token = self.refresh_token, None
        self.email, self._access_token, self._expires = '', None, 0
        return token


def revoke(token, request=http):
    status, _ = request(
        'POST',
        REVOKE_URL,
        urlencode({'token': token}).encode(),
        {'Content-Type': 'application/x-www-form-urlencoded'},
    )
    return status == 200
