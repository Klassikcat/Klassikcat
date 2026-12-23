#!/usr/bin/env python3
"""Fetch WakaTime language stats via OAuth 2.0 and update README.md."""

from __future__ import annotations

import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

API_BASE_URL = os.getenv("WAKATIME_API_BASE_URL", "https://api.wakatime.com/api/v1").rstrip("/")
TOKEN_URL = os.getenv("WAKATIME_TOKEN_URL", "https://wakatime.com/oauth/token")
STATS_RANGE = os.getenv("WAKATIME_RANGE", "last_7_days")
LANG_COUNT = int(os.getenv("WAKATIME_LANG_COUNT", "5"))
SECTION_NAME = os.getenv("WAKATIME_SECTION_NAME", "waka")
README_PATH = Path(os.getenv("README_PATH", "README.md"))
BLOCKS = "░▒▓█"
BAR_WIDTH = 25


def mask_github_secret(value: str) -> None:
    if value and os.getenv("GITHUB_ACTIONS") == "true":
        print(f"::add-mask::{value}", flush=True)


def parse_token_response(body: bytes, content_type: str) -> dict[str, str]:
    text = body.decode("utf-8", errors="replace").strip()
    if "application/json" in content_type or text.startswith("{"):
        parsed = json.loads(text)
        return {str(k): str(v) for k, v in parsed.items() if v is not None}
    parsed_qs = urllib.parse.parse_qs(text)
    return {k: v[0] for k, v in parsed_qs.items() if v}


def refresh_access_token() -> str:
    client_id = os.getenv("WAKATIME_CLIENT_ID", "").strip()
    client_secret = os.getenv("WAKATIME_CLIENT_SECRET", "").strip()
    refresh_token = os.getenv("WAKATIME_REFRESH_TOKEN", "").strip()
    redirect_uri = os.getenv("WAKATIME_REDIRECT_URI", "").strip()

    missing = [
        name
        for name, val in (
            ("WAKATIME_CLIENT_ID", client_id),
            ("WAKATIME_CLIENT_SECRET", client_secret),
            ("WAKATIME_REFRESH_TOKEN", refresh_token),
        )
        if not val
    ]
    if missing:
        raise RuntimeError(
            "Missing OAuth refresh credentials: " + ", ".join(missing)
        )

    payload: dict[str, str] = {
        "client_id": client_id,
        "client_secret": client_secret,
        "grant_type": "refresh_token",
        "refresh_token": refresh_token,
    }
    if redirect_uri:
        payload["redirect_uri"] = redirect_uri

    req = urllib.request.Request(
        TOKEN_URL,
        data=urllib.parse.urlencode(payload).encode("utf-8"),
        headers={
            "Accept": "application/json",
            "Content-Type": "application/x-www-form-urlencoded",
            "User-Agent": "waka-readme-oauth/1.0",
        },
        method="POST",
    )

    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            data = parse_token_response(resp.read(), resp.headers.get("Content-Type", ""))
    except urllib.error.HTTPError as exc:
        err_body = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(
            f"WakaTime OAuth token refresh failed with HTTP {exc.code}: {err_body[:300]}"
        ) from exc

    access_token = data.get("access_token", "").strip()
    if not access_token:
        raise RuntimeError("WakaTime OAuth token response did not include access_token")

    mask_github_secret(access_token)
    if data.get("refresh_token"):
        mask_github_secret(data["refresh_token"].strip())
    return access_token


def has_refresh_credentials() -> bool:
    return all(
        os.getenv(k, "").strip()
        for k in ("WAKATIME_CLIENT_ID", "WAKATIME_CLIENT_SECRET", "WAKATIME_REFRESH_TOKEN")
    )


def fetch_stats_with_token(access_token: str, max_retries: int = 3) -> dict:
    url = f"{API_BASE_URL}/users/current/stats/{urllib.parse.quote(STATS_RANGE, safe='')}"
    req = urllib.request.Request(
        url,
        headers={
            "Authorization": f"Bearer {access_token}",
            "Accept": "application/json",
            "User-Agent": "waka-readme-oauth/1.0",
        },
        method="GET",
    )

    for attempt in range(1, max_retries + 1):
        with urllib.request.urlopen(req, timeout=30) as resp:
            status = resp.status
            body = resp.read().decode("utf-8", errors="replace")
            if status == 202:
                if attempt < max_retries:
                    time.sleep(5)
                    continue
                raise RuntimeError("WakaTime stats are still calculating (HTTP 202); retry later")
            return json.loads(body)

    raise RuntimeError("Failed to fetch WakaTime stats")


def fetch_stats() -> dict:
    access_token = os.getenv("WAKATIME_ACCESS_TOKEN", "").strip()

    if access_token:
        try:
            return fetch_stats_with_token(access_token)
        except urllib.error.HTTPError as exc:
            if exc.code == 401 and has_refresh_credentials():
                print(
                    "Access token rejected (HTTP 401); refreshing via OAuth refresh_token...",
                    file=sys.stderr,
                )
                access_token = refresh_access_token()
            else:
                err_body = exc.read().decode("utf-8", errors="replace")
                raise RuntimeError(
                    f"WakaTime stats API failed with HTTP {exc.code}: {err_body[:300]}"
                ) from exc
    elif has_refresh_credentials():
        access_token = refresh_access_token()
    else:
        raise RuntimeError(
            "No WakaTime OAuth credentials configured. Set WAKATIME_ACCESS_TOKEN, "
            "or set WAKATIME_CLIENT_ID, WAKATIME_CLIENT_SECRET, and WAKATIME_REFRESH_TOKEN."
        )

    try:
        return fetch_stats_with_token(access_token)
    except urllib.error.HTTPError as exc:
        err_body = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(
            f"WakaTime stats API failed with HTTP {exc.code}: {err_body[:300]}"
        ) from exc


def make_graph(percent: float, width: int = BAR_WIDTH) -> str:
    clamped = max(0.0, min(100.0, float(percent)))
    steps = len(BLOCKS) - 1
    total = round(clamped / 100.0 * width * steps)
    full, rem = divmod(total, steps)
    bar = BLOCKS[-1] * full
    if rem:
        bar += BLOCKS[rem]
    return bar.ljust(width, BLOCKS[0])[:width]


HARNESSES = {
    "pi": "Pi", "claude code": "Claude Code", "opencode": "OpenCode",
    "opencode cli": "OpenCode", "codex cli": "Codex CLI", "codex exec": "Codex Exec",
    "codex vscode": "Codex VS Code", "gemini cli": "Gemini CLI", "amp cli": "Amp CLI",
    "antigravity cli": "Antigravity CLI", "antigravity desktop": "Antigravity Desktop",
    "open design": "Open Design",
}


def render_ai(data: dict) -> str:
    editors = data.get("editors") or []
    seconds = next((c["total_seconds"] for c in data.get("categories") or []
                    if c["name"] == "AI Coding" and c.get("total_seconds") is not None), None)
    if seconds is None and editors and all("ai_coding_seconds" in e for e in editors):
        seconds = sum(float(e["ai_coding_seconds"] or 0) for e in editors)

    metrics = []
    if seconds is not None:
        hours, minutes = divmod(int(float(seconds) // 60), 60)
        metrics.append(f"**AI Coding:** {hours}h {minutes}m")
    harnesses = [e for e in editors if e["name"].casefold() in HARNESSES]
    if harnesses:
        top = max(harnesses, key=lambda e: float(e["percent"]))
        name = HARNESSES[top["name"].casefold()]
        metrics.append(f"**Primary harness:** {name} ({float(top['percent']):.2f}% of editor time)")
    if not metrics:
        return ""

    period = STATS_RANGE.replace("_", " ").capitalize()
    return f"🤖 **{period}** · " + " · ".join(metrics) + "\n\n"


def render_stats(languages: list[dict], limit: int = LANG_COUNT) -> str:
    top_langs = languages[:limit]
    if not top_langs:
        return ""

    name_width = max(max(len(lang["name"]) for lang in top_langs) + 5, 15)
    time_width = max(max(len(lang["text"]) for lang in top_langs) + 8, 22)

    lines = []
    for lang in top_langs:
        name = lang["name"].ljust(name_width)
        duration = lang["text"].ljust(time_width)
        bar = make_graph(lang["percent"])
        percent = f"{float(lang['percent']):05.2f} %"
        lines.append(f"{name}{duration}{bar}   {percent}")

    return "```txt\n" + "\n".join(lines) + "\n```"


def update_readme(readme_path: Path, rendered_block: str, section_name: str = SECTION_NAME) -> bool:
    original = readme_path.read_text(encoding="utf-8")
    start_tag = f"<!--START_SECTION:{section_name}-->"
    end_tag = f"<!--END_SECTION:{section_name}-->"
    pattern = re.compile(
        rf"({re.escape(start_tag)})(.*?)({re.escape(end_tag)})",
        flags=re.DOTALL,
    )

    if not pattern.search(original):
        raise RuntimeError(
            f"Could not find section markers {start_tag} ... {end_tag} in {readme_path}"
        )

    replacement = f"{start_tag}\n\n{rendered_block}\n\n{end_tag}"
    updated = pattern.sub(lambda _: replacement, original, count=1)

    if updated == original:
        return False

    readme_path.write_text(updated, encoding="utf-8")
    return True


def main() -> int:
    payload = fetch_stats()
    data = payload.get("data", {})
    languages = data.get("languages") or []
    if not languages:
        print("No WakaTime language stats returned for range; skipping README update.")
        return 0

    rendered = render_ai(data) + render_stats(languages, limit=LANG_COUNT)
    changed = update_readme(README_PATH, rendered, section_name=SECTION_NAME)
    if changed:
        print(f"Updated {README_PATH} with {min(len(languages), LANG_COUNT)} languages.")
    else:
        print(f"{README_PATH} is already up to date.")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"Error: {exc}", file=sys.stderr)
        raise SystemExit(1)
