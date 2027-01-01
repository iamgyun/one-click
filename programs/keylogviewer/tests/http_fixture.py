"""Isolated authenticated/loopback adapter for existing data-playback tests.

Authentication itself is exercised with the real manager in test_auth*.py.
This adapter never reads the developer's credential or certificate files.
"""
from ucc_viewer.server import create_server


class AuthenticatedFixture:
    def allows_client(self, address):
        return address == "127.0.0.1"

    def verify_cookie(self, headers):
        return True

    def remaining_seconds(self, headers):
        return 600


def local_test_server(*args, **kwargs):
    kwargs.setdefault("auth", AuthenticatedFixture())
    kwargs.setdefault("tls_context", None)
    return create_server(*args, **kwargs)
