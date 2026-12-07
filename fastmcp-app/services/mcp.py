"""Configure the shared bus across native defaults and registered client accounts."""

import hashlib
import shutil
from urllib.parse import urlsplit

from adapters.client_config import configure, target
from config import endpoint
from contracts import JsonObject
from exceptions import BusError
from locking import lock
from models.mcp import SetupResult
from services.profiles import Profiles
from utils.validation import clean_text


def setup(
    profiles: Profiles,
    client: str | None = None,
    account: str | None = None,
    url: str | None = None,
    *,
    dry_run: bool = False,
) -> JsonObject:
    if account is not None and client is None:
        raise BusError("--account requires a client")
    url = url or endpoint()
    clean_text(url, "MCP URL")
    parsed = urlsplit(url)
    if (
        parsed.scheme not in {"http", "https"}
        or not parsed.hostname
        or parsed.fragment
        or parsed.username is not None
        or parsed.password is not None
    ):
        raise BusError("MCP URL must be an absolute HTTP(S) URL without credentials or a fragment")
    # Reading port validates malformed ports even when the rest of the URL parses.
    if parsed.port is not None and parsed.port < 1:
        raise BusError("MCP URL port must be between 1 and 65535")
    selected = [profiles.get(client, account)] if client and account else profiles.list(client)
    results: list[SetupResult] = []
    covered: set[str] = set()
    for profile in selected:
        result = SetupResult(
            client=profile["client"], account=profile["name"], path="", status="error"
        )
        try:
            launch = profiles.prepare((profile["client"],), profile["name"])
            config = target(launch)
            result["path"] = str(config.path)
            if config.client == "agy" and config.env.get("TMUXBUS_API_TOKEN"):
                result["detail"] = "AGY stores the bearer header in this private file"
            installed = shutil.which(profile["client"], path=launch.env.get("PATH")) is not None
            if profile["name"] == "default" and not installed and not config.path.exists():
                result["status"] = "skipped"
                result["detail"] = "Client is not installed and has no user configuration"
            elif str(config.path) in covered:
                result["status"] = "skipped"
                result["detail"] = "Shared configuration already covered"
            elif dry_run:
                result["status"] = "planned"
                covered.add(str(config.path))
            else:
                key = hashlib.sha256(str(config.path).encode()).hexdigest()
                with lock(profiles.store.path.parent / "locks", f"mcp-{key}"):
                    changed = configure(config, url)
                result["status"] = "configured" if changed else "unchanged"
                covered.add(str(config.path))
        except (BusError, OSError, ValueError) as error:
            result["detail"] = str(error)
        results.append(result)
    return {
        "url": url,
        "dry_run": dry_run,
        "results": results,
        "errors": sum(result["status"] == "error" for result in results),
    }
