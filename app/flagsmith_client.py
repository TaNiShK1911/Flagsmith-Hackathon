"""Flagsmith integration: read-only flag evaluation via Edge API."""
from __future__ import annotations
import httpx
from app.shared import FLAGSMITH_API_URL, FLAGSMITH_SERVER_KEY


async def get_flags_for_identity(identity: str, traits: dict | None = None) -> dict:
    """
    Get flags for an identity with traits using the Flagsmith Edge API.
    Returns a dict of flag_name -> value.
    """
    payload: dict = {"identifier": identity}
    if traits:
        payload["traits"] = [{"trait_key": k, "trait_value": v} for k, v in traits.items()]

    async with httpx.AsyncClient() as client:
        resp = await client.post(
            f"{FLAGSMITH_API_URL}identities/",
            json=payload,
            headers={"X-Environment-Key": FLAGSMITH_SERVER_KEY},
            timeout=10,
        )
        resp.raise_for_status()
        data = resp.json()

    flags = {}
    for flag in data.get("flags", []):
        feature = flag.get("feature", {})
        name = feature.get("name", "")
        value = flag.get("feature_state_value")
        flags[name] = value
    return flags


async def get_flag_value(flag_name: str) -> str | None:
    """Get a single flag's default value (no identity)."""
    async with httpx.AsyncClient() as client:
        resp = await client.get(
            f"{FLAGSMITH_API_URL}flags/",
            headers={"X-Environment-Key": FLAGSMITH_SERVER_KEY},
            timeout=10,
        )
        resp.raise_for_status()
        data = resp.json()

    for flag in data:
        feature = flag.get("feature", {})
        if feature.get("name") == flag_name:
            return flag.get("feature_state_value")
    return None
