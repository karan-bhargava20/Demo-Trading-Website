"""Verify a Google Identity Services test credential without printing it."""

import os
from getpass import getpass

from google.auth.exceptions import GoogleAuthError
from google.auth.transport.requests import Request
from google.oauth2.id_token import verify_oauth2_token


def main() -> int:
    audience = os.getenv("GOOGLE_CLIENT_ID")
    if not audience:
        print("GOOGLE_CLIENT_ID is missing.")
        return 1
    credential = getpass("Google ID token: ")
    try:
        claims = verify_oauth2_token(credential, Request(), audience=audience)
    except (GoogleAuthError, ValueError):
        print("Google credential verification failed.")
        return 1
    if claims.get("email_verified") is not True or not claims.get("sub"):
        print("Google credential lacks a verified email or subject.")
        return 1
    print("Google ID token verified.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
