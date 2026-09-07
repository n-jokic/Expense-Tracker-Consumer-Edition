"""Authentication dependency boundary for the desktop API."""

from typing import Annotated, Any

from fastapi import Header

from db import device_by_token


def get_current_user(authorization: Annotated[str | None, Header()] = None) -> dict[str, Any] | None:
    """Resolve an existing application token; replace/override this later for web auth."""
    if not authorization or not authorization.startswith("Bearer "):
        return None
    device = device_by_token(authorization.removeprefix("Bearer ").strip())
    if isinstance(device, dict) and "id" in device:
        device = {**device, "device_id": device["id"]}
        device.pop("id")
    return device
