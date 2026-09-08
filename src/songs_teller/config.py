"""
Configuration loader for Song Teller.
"""

import json
import logging
import os
from typing import Any, Dict, Optional

from dotenv import load_dotenv

from songs_teller.utils import get_config_path

logger = logging.getLogger(__name__)

# Shared config dict — populated by load_config(), imported by other modules.
config: Dict[str, Any] = {}


def _project_dotenv() -> Optional[str]:
    """Il ``config/.env`` del progetto, se c'e' da leggere."""
    path = get_config_path(".env")
    return str(path) if path.is_file() else None


def load_config() -> Dict[str, Any]:
    """
    Load configuration from config.json and .env into the shared dict.

    Returns:
        The loaded configuration dictionary
    """
    # Il .env sta in config/, accanto a config.json, dove una load_dotenv()
    # senza argomenti non lo troverebbe mai: quella risale a partire dalla
    # cartella corrente, e l'app non viene avviata da config/. I due .bat
    # passano DOTENV_PATH e quindi funzionavano, ma un semplice
    # `python -m songs_teller.api` restava senza chiave. Ordine: il percorso
    # esplicito, poi il file del progetto, infine un eventuale .env accanto a
    # chi ci ha avviati.
    #
    # override=True: senza, una variabile gia' presente nell'ambiente ereditato
    # vince sul .env. Il muter lancia l'API con os.environ.copy(), quindi una
    # chiave esportata nella shell surclasserebbe in silenzio quella del file,
    # e sostituirla nel .env non avrebbe alcun effetto. Il .env di progetto e'
    # la fonte di verita'.
    dotenv_path = os.environ.get("DOTENV_PATH") or _project_dotenv()
    if dotenv_path is not None:
        load_dotenv(dotenv_path, override=True)
    else:
        load_dotenv(override=True)
    try:
        config_path = get_config_path("config.json")

        if config_path.exists():
            with open(config_path, "r", encoding="utf-8") as f:
                config.update(json.load(f))
    except Exception as e:
        logger.warning("Error loading config: %s", e)
    return config
