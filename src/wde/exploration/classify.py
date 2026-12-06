"""CRUD classification from observed behaviour (plan.md F2).

Classification is based primarily on the *observed* network exchange (method +
path shape), with label heuristics as a fallback. An observed DELETE wins over
a friendly button label; nothing is classified without evidence.
"""

from __future__ import annotations

import re

CRUD_CREATE = "create"
CRUD_READ = "read"
CRUD_UPDATE = "update"
CRUD_DELETE = "delete"
CRUD_SEARCH = "search"
CRUD_OTHER = "other"

_CREATE_PATH = re.compile(r"(create|add|new|/resource[s]?/?$)", re.IGNORECASE)
_UPDATE_PATH = re.compile(r"(update|edit|/put\b|patch)", re.IGNORECASE)
_DELETE_PATH = re.compile(r"(delete|remove|destroy)", re.IGNORECASE)
_SEARCH_PATH = re.compile(r"(search|query|filter|find\?)", re.IGNORECASE)
_LIST_PATH = re.compile(r"(list|all|/feed|/items)", re.IGNORECASE)

_CREATE_LABEL = re.compile(r"\b(create|add|new|save)\b", re.IGNORECASE)
_UPDATE_LABEL = re.compile(r"\b(update|edit|modify|change)\b", re.IGNORECASE)
_DELETE_LABEL = re.compile(r"\b(delete|remove|destroy)\b", re.IGNORECASE)
_SEARCH_LABEL = re.compile(r"\b(search|filter|find)\b", re.IGNORECASE)


def classify_exchange(method: str, path: str) -> str:
    """Classify from the observed HTTP exchange — the primary evidence (F2)."""
    method = method.upper()
    if method == "DELETE":
        return CRUD_DELETE
    if method in {"POST"} and _CREATE_PATH.search(path):
        return CRUD_CREATE
    if method == "POST" and _SEARCH_PATH.search(path):
        return CRUD_SEARCH
    if method in {"PUT", "PATCH"}:
        return CRUD_UPDATE
    if method == "POST":
        return CRUD_CREATE
    if method == "GET":
        if _SEARCH_PATH.search(path):
            return CRUD_SEARCH
        if _LIST_PATH.search(path) or path.rstrip("/").count("/") <= 1:
            return CRUD_READ
        return CRUD_READ
    return CRUD_OTHER


def classify_label(label: str) -> str:
    """Label-based fallback, used only when no network evidence exists (F2)."""
    if _DELETE_LABEL.search(label):
        return CRUD_DELETE
    if _UPDATE_LABEL.search(label):
        return CRUD_UPDATE
    if _CREATE_LABEL.search(label):
        return CRUD_CREATE
    if _SEARCH_LABEL.search(label):
        return CRUD_SEARCH
    return CRUD_OTHER


def classify_action(method: str | None, path: str | None, label: str) -> tuple[str, str]:
    """Return (classification, evidence) with exchange evidence taking precedence."""
    if method and path:
        return classify_exchange(method, path), "network"
    return classify_label(label), "label"
