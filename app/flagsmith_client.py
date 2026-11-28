"""Flagsmith integration: read flags by identity+traits, and write via API."""
from __future__ import annotations
import httpx
from app.shared import FLAGSMITH_SERVER_KEY, FLAGSMITH_WRITE_API_KEY, FLAGSMITH_API_URL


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


async def update_flag_segment_override(
    flag_name: str, segment_id: str, new_value: str, value_type: str = "unicode"
) -> dict:
    """
    Update a flag's value for a specific segment using the Flagsmith API.
    This requires the WRITE API key.
    """
    # The Flagsmith API for segment overrides uses the admin API
    # For the hackathon, we primarily use the CLI — this is a fallback
    async with httpx.AsyncClient() as client:
        # First, get the feature ID
        resp = await client.get(
            f"{FLAGSMITH_API_URL}flags/",
            headers={"X-Environment-Key": FLAGSMITH_SERVER_KEY},
            timeout=10,
        )
        resp.raise_for_status()
        flags = resp.json()

        feature_id = None
        for flag in flags:
            feature = flag.get("feature", {})
            if feature.get("name") == flag_name:
                feature_id = feature.get("id")
                break

        if not feature_id:
            return {"error": f"Flag '{flag_name}' not found"}

        return {
            "status": "use_cli",
            "command": f'flagsmith flag update {flag_name} --value "{new_value}" --segment {segment_id}',
            "note": "Segment overrides are best done via CLI. See executor.",
        }
