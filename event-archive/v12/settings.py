"""Validated V12 deployment settings; immutable database naming for archive compatibility."""
import json
import re
import shlex
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
CONFIG = ROOT / "settings.local.json" if (ROOT / "settings.local.json").is_file() else ROOT / "settings.json"
KEYS = {
    "network": "NETWORK",
    "mongo_container": "MONGO",
    "mongo_volume": "VOLUME",
    "worker_container": "WORKER",
    "redis_container": "REDIS",
    "delta_mongo_container": "DELTA_MONGO",
    "delta_mongo_volume": "DELTA_VOLUME",
    "delta_port": "DELTA_PORT",
    "juno_container": "JUNO",
    "influence_image": "IMAGE",
    "database": "DB",
    "disposable_database": "DISPOSABLE_DB",
    "mongo_cache_gb": "MONGO_CACHE_GB",
    "delta_mongo_cache_gb": "DELTA_MONGO_CACHE_GB",
    "restore_parallel_collections": "RESTORE_PARALLEL_COLLECTIONS",
    "restore_insertion_workers": "RESTORE_INSERTION_WORKERS",
}


def load_settings():
    settings = json.loads(CONFIG.read_text())
    if set(settings) != set(KEYS):
        raise ValueError(f"settings.json must contain exactly: {sorted(KEYS)}")
    name_re = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_.-]*")
    for key in KEYS:
        if key in ("mongo_cache_gb", "delta_mongo_cache_gb"):
            if type(settings[key]) is not int or not 1 <= settings[key] <= 16:
                raise ValueError(f"{key} must be an integer between 1 and 16 GiB")
        elif key in ("restore_parallel_collections", "restore_insertion_workers"):
            if type(settings[key]) is not int or not 1 <= settings[key] <= 4:
                raise ValueError(f"{key} must be an integer between 1 and 4")
        elif key == "delta_port":
            if type(settings[key]) is not int or not 1024 <= settings[key] <= 65535:
                raise ValueError("delta_port must be an unprivileged TCP port")
        elif not isinstance(settings[key], str) or not name_re.fullmatch(settings[key]):
            # image uses an additional colon for its tag
            if key != "influence_image" or not isinstance(settings[key], str) or not re.fullmatch(r"[a-zA-Z0-9_.:/-]+", settings[key]):
                raise ValueError(f"Unsafe setting: {key}")
    names = [settings[k] for k in ("mongo_container", "worker_container", "redis_container", "delta_mongo_container")]
    if len(set(names)) != len(names):
        raise ValueError("Docker container names must be distinct")
    if settings["mongo_container"] == settings["delta_mongo_container"] or settings["mongo_volume"] == settings["delta_mongo_volume"]:
        raise ValueError("MongoDB volumes must be distinct")
    if not all(name.startswith("influence-v12-") for name in names):
        raise ValueError("V12 container names must begin with influence-v12-")
    if not settings["mongo_volume"].startswith("influence-v12-") or not settings["delta_mongo_volume"].startswith("influence-v12-"):
        raise ValueError("V12 volumes must begin with influence-v12-")
    # Existing checkpoint archives have database names baked into their metadata.
    if settings["database"] != "v12_reconstruction":
        raise ValueError("database must stay v12_reconstruction for archive compatibility")
    if settings["disposable_database"] != "v12_disposable_regeneration":
        raise ValueError("disposable_database must stay v12_disposable_regeneration for existing verification archives")
    return settings


if __name__ == "__main__":
    conf = load_settings()
    if sys.argv[1:] != ["shell"]:
        raise SystemExit("Usage: python3 settings.py shell")
    for key, shell_key in KEYS.items():
        print(f"{shell_key}={shlex.quote(str(conf[key]))}")
