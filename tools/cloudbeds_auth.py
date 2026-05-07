"""
Cloudbeds OAuth2 Authorization Flow
Opens browser for authorization, catches the redirect locally,
exchanges the code for tokens, and saves them to .env.

# Templatized for the hotel-operator-suite. See .env.example for required environment variables.

Usage:
    python tools/cloudbeds_auth.py
"""

import os
import ssl
import subprocess
import sys
import threading
import webbrowser
from http.server import HTTPServer, BaseHTTPRequestHandler
from urllib.parse import urlparse, parse_qs

import requests
from dotenv import load_dotenv, set_key

ENV_PATH = os.path.join(os.path.dirname(__file__), "..", ".env")
TMP_DIR = os.path.join(os.path.dirname(__file__), "..", ".tmp")
CERT_FILE = os.path.join(TMP_DIR, "localhost.pem")
KEY_FILE = os.path.join(TMP_DIR, "localhost-key.pem")

load_dotenv(ENV_PATH)

CLIENT_ID = os.getenv("CLOUDBEDS_CLIENT_ID")
CLIENT_SECRET = os.getenv("CLOUDBEDS_CLIENT_SECRET")
REDIRECT_URI = os.getenv("CLOUDBEDS_REDIRECT_URI", "https://localhost:5000/callback")
CB_HOST = os.getenv("CLOUDBEDS_HOST", "hotels.cloudbeds.com")
TOKEN_URL = f"https://{CB_HOST}/api/v1.2/access_token"
AUTH_URL = f"https://{CB_HOST}/api/v1.2/oauth"


class CallbackHandler(BaseHTTPRequestHandler):
    """Handles the OAuth2 redirect callback."""

    auth_code = None

    def do_GET(self):
        parsed = urlparse(self.path)
        params = parse_qs(parsed.query)

        if "code" in params:
            CallbackHandler.auth_code = params["code"][0]
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            self.wfile.write(b"<h2>Authorization successful!</h2><p>You can close this tab.</p>")
        else:
            error = params.get("error", ["unknown"])[0]
            self.send_response(400)
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            self.wfile.write(f"<h2>Authorization failed: {error}</h2>".encode())

    def log_message(self, format, *args):
        pass  # Suppress server logs


def ensure_ssl_cert():
    """Generate a self-signed SSL certificate if one doesn't exist."""
    os.makedirs(TMP_DIR, exist_ok=True)
    if os.path.exists(CERT_FILE) and os.path.exists(KEY_FILE):
        return
    print("Generating self-signed SSL certificate for localhost...")
    subprocess.run([
        "openssl", "req", "-x509", "-newkey", "rsa:2048",
        "-keyout", KEY_FILE, "-out", CERT_FILE,
        "-days", "365", "-nodes",
        "-subj", "/CN=localhost",
        "-addext", "subjectAltName=DNS:localhost,IP:127.0.0.1",
    ], check=True, capture_output=True)


def exchange_code_for_tokens(code):
    """Exchange authorization code for access and refresh tokens."""
    response = requests.post(TOKEN_URL, data={
        "grant_type": "authorization_code",
        "client_id": CLIENT_ID,
        "client_secret": CLIENT_SECRET,
        "redirect_uri": REDIRECT_URI,
        "code": code,
    })
    data = response.json()
    if response.status_code != 200:
        print(f"Token exchange failed ({response.status_code}): {data}")
        sys.exit(1)
    return data


def save_tokens(access_token, refresh_token):
    """Write tokens back to .env file."""
    env_path = os.path.abspath(ENV_PATH)
    set_key(env_path, "CLOUDBEDS_ACCESS_TOKEN", access_token)
    set_key(env_path, "CLOUDBEDS_REFRESH_TOKEN", refresh_token)


def main():
    if not CLIENT_ID or not CLIENT_SECRET:
        print("Error: CLOUDBEDS_CLIENT_ID and CLOUDBEDS_CLIENT_SECRET must be set in .env")
        sys.exit(1)

    # Parse port from redirect URI
    parsed_redirect = urlparse(REDIRECT_URI)
    port = parsed_redirect.port or 5000

    # Generate SSL cert and start HTTPS server BEFORE opening browser
    ensure_ssl_cert()
    server = HTTPServer(("", port), CallbackHandler)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(CERT_FILE, KEY_FILE)
    server.socket = context.wrap_socket(server.socket, server_side=True)
    server.timeout = 120  # 2 minute timeout

    print(f"HTTPS callback server listening on port {port}...")

    # Build authorization URL and open browser AFTER server is ready
    auth_url = f"{AUTH_URL}?client_id={CLIENT_ID}&redirect_uri={REDIRECT_URI}&response_type=code"
    print(f"Opening browser for Cloudbeds authorization...")
    print(f"  {auth_url}")
    webbrowser.open(auth_url)

    # Handle requests until we get the code or timeout
    # Browsers may send multiple requests (favicon, preflight, etc.)
    for _ in range(10):
        server.handle_request()
        if CallbackHandler.auth_code:
            break

    if not CallbackHandler.auth_code:
        print("Error: No authorization code received.")
        print("If the browser showed a timeout/cert error, try:")
        print("  1. Open the URL above in an incognito window")
        print("  2. When the browser shows the cert warning, click 'Advanced' > 'Proceed'")
        sys.exit(1)

    print("Authorization code received. Exchanging for tokens...")
    token_data = exchange_code_for_tokens(CallbackHandler.auth_code)

    access_token = token_data.get("access_token")
    refresh_token = token_data.get("refresh_token")

    if not access_token:
        print(f"Error: Token exchange failed. Response: {token_data}")
        sys.exit(1)

    save_tokens(access_token, refresh_token)
    print("Tokens saved to .env successfully!")


if __name__ == "__main__":
    main()
