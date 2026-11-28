import json
from http.client import HTTPException
from urllib.parse import urlsplit
from urllib.request import urlopen

from pydantic import HttpUrl


class CatalogError(Exception):
    pass


def list_ollama_models(base_url: HttpUrl | str) -> list[str]:
    address = urlsplit(str(base_url))
    if address.scheme not in ("http", "https") or not address.netloc:
        raise CatalogError("Indica un URL HTTP o HTTPS per Ollama.")
    if address.username is not None or address.query or address.fragment:
        raise CatalogError("L'URL di Ollama deve contenere solo l'indirizzo e l'eventuale percorso di base.")

    try:
        with urlopen(str(base_url).rstrip("/") + "/api/tags", timeout=5) as response:
            payload = json.load(response)
    except (OSError, HTTPException) as error:
        raise CatalogError("Impossibile leggere l'elenco dei modelli da Ollama. Controlla l'URL e riprova.") from error
    except (UnicodeDecodeError, ValueError) as error:
        raise CatalogError("Ollama ha restituito un elenco dei modelli illeggibile.") from error

    models = payload.get("models") if isinstance(payload, dict) else None
    if not isinstance(models, list):
        raise CatalogError("Ollama ha restituito un elenco dei modelli inatteso.")
    names = set()
    for model in models:
        if not isinstance(model, dict):
            continue
        name = model.get("name") or model.get("model")
        if isinstance(name, str) and name.strip():
            names.add(name.strip())
    return sorted(names, key=lambda name: (name.casefold(), name))
