import json
from http.client import HTTPException
from urllib.parse import urlsplit
from urllib.request import urlopen

from pydantic import HttpUrl

from app.i18n import AppError


class CatalogError(AppError):
    status_code = 502


def list_ollama_models(base_url: HttpUrl | str) -> list[str]:
    address = urlsplit(str(base_url))
    if address.scheme not in ("http", "https") or not address.netloc:
        raise CatalogError("error.ollama_catalog.invalid_url")
    if address.username is not None or address.query or address.fragment:
        raise CatalogError("error.ollama_catalog.url_extra_parts")

    try:
        with urlopen(str(base_url).rstrip("/") + "/api/tags", timeout=5) as response:
            payload = json.load(response)
    except (OSError, HTTPException) as error:
        raise CatalogError("error.ollama_catalog.unreachable", url=str(base_url)) from error
    except (UnicodeDecodeError, ValueError) as error:
        raise CatalogError("error.ollama_catalog.unreadable") from error

    models = payload.get("models") if isinstance(payload, dict) else None
    if not isinstance(models, list):
        raise CatalogError("error.ollama_catalog.unexpected")
    names = set()
    for model in models:
        if not isinstance(model, dict):
            continue
        name = model.get("name") or model.get("model")
        if isinstance(name, str) and name.strip():
            names.add(name.strip())
    return sorted(names, key=lambda name: (name.casefold(), name))
