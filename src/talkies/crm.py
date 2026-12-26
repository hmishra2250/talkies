"""Explicit meeting associations for generic CRM webhook automations. Never sends."""

from __future__ import annotations

import json
import sys
from collections.abc import Callable
from typing import Any

from .text import for_terminal, json_for_terminal

FIELDS = ("deal_id", "contact_id", "company_id")


def clean_ids(raw: Any) -> dict[str, str]:
    if not isinstance(raw, dict) or set(raw) - set(FIELDS):
        raise ValueError("CRM links accept only deal_id, contact_id and company_id")
    result = {}
    for key, value in raw.items():
        if not isinstance(value, str) or not value.strip() or len(value) > 200:
            raise ValueError("CRM IDs must contain 1 to 200 characters")
        if any(not char.isprintable() for char in value):
            raise ValueError("CRM IDs cannot contain control characters")
        result[key] = value.strip()
    return result


def run(args: Any, *, ask: Callable[[dict], dict]) -> int:
    links = {
        f"{key}_id": getattr(args, key)
        for key in ("deal", "contact", "company")
        if getattr(args, key) is not None
    }
    try:
        links = clean_ids(links)
        if args.transcript_id <= 0:
            raise ValueError("Choose a saved meeting ID")
        if args.preview:
            if links or args.clear:
                raise ValueError("Save CRM links first, then preview them separately")
            # As Share, Send to asks for it, with nothing in Share left out or said another way.
            shared = ["notes", "transcript"] if args.transcript else ["notes"]
            request = {
                "command": "send_preview",
                "transcript_id": args.transcript_id,
                "destination_name": args.preview,
                "parts": ["notes"],
                "paper": {"parts": shared},
            }
        else:
            if args.clear and links:
                raise ValueError("Choose CRM IDs or --clear")
            if args.transcript:
                raise ValueError("--transcript requires --preview")
            request = {"command": "crm_link", "transcript_id": args.transcript_id}
            if links or args.clear:  # with neither, it says what is attached
                request["crm"] = links
        response = ask(request)
        if not response.get("ok"):
            raise ValueError(response.get("error") or "CRM operation failed")
        if args.preview:
            preview = response["preview"]
            if preview["destination"]["kind"] != "webhook":
                raise ValueError("Choose a generic webhook destination for CRM")
            print(json_for_terminal(preview))
        else:
            print(json.dumps({"crm": response["crm"], "sync_key": response["sync_key"]}))
        return 0
    except (ValueError, OSError, RuntimeError) as exc:
        print(f"talkies crm: {for_terminal(exc)}", file=sys.stderr)
        return 1
