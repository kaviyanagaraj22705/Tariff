"""Thin HTTP client for the FastAPI backend. The UI never touches the database or business rules directly."""
from __future__ import annotations

import os

import requests
import streamlit as st

BASE = os.getenv("API_BASE_URL", "http://127.0.0.1:8000").rstrip("/") + "/api"


class ApiError(Exception):
    pass


def _handle(r: requests.Response):
    if r.status_code >= 400:
        try:
            detail = r.json().get("detail", r.text)
        except ValueError:
            detail = r.text
        raise ApiError(str(detail))
    ct = r.headers.get("content-type", "")
    return r.json() if "json" in ct else r.content


def get(path: str, **params):
    try:
        return _handle(requests.get(f"{BASE}{path}", params=params or None, timeout=60))
    except requests.ConnectionError:
        st.error(f"Cannot reach the API at {BASE}. Start it with: uvicorn backend.app.main:app --port 8000", icon=":material/error:")
        st.stop()


def post(path: str, json: dict | None = None, **params):
    """Returns (ok, payload_or_error_message). Business-rule rejections (HTTP 409/422) come back as messages."""
    try:
        return True, _handle(requests.post(f"{BASE}{path}", json=json, params=params or None, timeout=120))
    except ApiError as e:
        return False, str(e)
    except requests.ConnectionError:
        return False, f"Cannot reach the API at {BASE}"


def upload(path: str, data: dict, filename: str, content: bytes):
    try:
        return True, _handle(requests.post(f"{BASE}{path}", data=data, files={"file": (filename, content)}, timeout=120))
    except ApiError as e:
        return False, str(e)
