"""
demo_mock.py

Local HTTP interception layer for the public-safe demo deployment.
Replaces requests.get, requests.post, and requests.put in-process so that
no external API calls, production credentials, or real customer records
are accessed when running the demo on Fly.io or locally.
"""

import requests


class _MockResponse:
    """Minimal stand-in for requests.Response used by the order portal."""

    def __init__(self, status_code=200, payload=None):
        self.status_code = status_code
        self._payload = payload or {}
        self.ok = 200 <= status_code < 300
        self.text = str(self._payload)
        self.headers = {"Content-Type": "application/json"}

    def json(self):
        return self._payload

    def raise_for_status(self):
        if not self.ok:
            raise requests.RequestException(f"Mock HTTP {self.status_code}")


# ---------------------------------------------------------------------------
# Intercepted HTTP handlers
# ---------------------------------------------------------------------------

def _mock_get(url, *args, **kwargs):
    """Return empty collection payloads for catalog/invoice lookup requests."""
    return _MockResponse(200, {"salesInvoices": [], "inventoryItems": [], "customers": []})


def _mock_post(url, *args, **kwargs):
    """Simulate successful creation of a new wholesale order."""
    return _MockResponse(200, {"Key": "demo-order-0001", "Reference": "DEMO-1001"})


def _mock_put(url, *args, **kwargs):
    """Simulate successful update/amendment of an existing order."""
    return _MockResponse(200, {"Key": "demo-order-0001", "Reference": "DEMO-1001"})


# Monkey-patch requests methods at import time for isolated demo execution.
requests.get = _mock_get
requests.post = _mock_post
requests.put = _mock_put
