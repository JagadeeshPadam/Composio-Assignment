#!/usr/bin/env python3
"""
Fetch all GOOGLESUPER and GITHUB tools from Composio API using curl subprocess.
"""
import json
import subprocess
import time
import sys

API_KEY = "ak_fUFmyDOLUfA81F3SOzeI"
BASE_URL = "https://backend.composio.dev/api/v2/actions"


def fetch_page(app_name: str, page: int, limit: int = 100) -> dict:
    """Fetch a single page of tools using curl."""
    url = f"{BASE_URL}?apps={app_name}&limit={limit}&page={page}"
    result = subprocess.run(
        ["curl", "-s", "-H", f"x-api-key: {API_KEY}", url],
        capture_output=True, text=True, timeout=30
    )
    if result.returncode != 0:
        raise RuntimeError(f"curl failed: {result.stderr}")
    return json.loads(result.stdout)


def fetch_all_tools(app_name: str) -> list:
    """Fetch all tools for a given app."""
    all_tools = []
    page = 1

    # Get first page to learn totalPages
    print(f"  [{app_name}] Fetching page 1 ...", flush=True)
    data = fetch_page(app_name, page=1)
    total_pages = data.get("totalPages", 1)
    items = data.get("items", [])
    all_tools.extend(items)
    print(f"  [{app_name}] page 1/{total_pages} — got {len(items)} items", flush=True)

    for page in range(2, total_pages + 1):
        print(f"  [{app_name}] Fetching page {page}/{total_pages} ...", flush=True)
        data = fetch_page(app_name, page=page)
        items = data.get("items", [])
        all_tools.extend(items)
        time.sleep(0.1)

    print(f"  [{app_name}] Total: {len(all_tools)} tools", flush=True)
    return all_tools


def extract_slim(tools: list, prefix: str) -> list:
    """Extract minimal schema info for dependency analysis."""
    slim = []
    for t in tools:
        if not t["name"].startswith(prefix):
            continue

        params_schema = t.get("parameters", {})
        props = params_schema.get("properties", {})
        required = params_schema.get("required", [])

        # Parse response schema
        resp = t.get("response", {})
        resp_data = {}
        if isinstance(resp, dict):
            # Try data.properties first
            data_obj = resp.get("properties", {}).get("data", {})
            if isinstance(data_obj, dict):
                resp_data = data_obj.get("properties", {})
            if not resp_data:
                resp_data = resp.get("properties", {})

        slim.append({
            "name": t["name"],
            "displayName": t.get("displayName", t["name"]),
            "description": (t.get("description", "") or "")[:300],
            "required_params": required,
            "params": {
                k: {
                    "type": v.get("type", "any"),
                    "description": (v.get("description", "") or "")[:150],
                    "title": v.get("title", k),
                    "examples": v.get("examples", [])[:2],
                }
                for k, v in props.items()
            },
            "output_fields": {
                k: {
                    "type": v.get("type", "any"),
                    "description": (v.get("description", "") or "")[:150],
                    "title": v.get("title", k),
                }
                for k, v in resp_data.items()
            },
        })
    return slim


if __name__ == "__main__":
    print("=" * 60)
    print("Fetching GOOGLESUPER tools...")
    print("=" * 60)
    gs_tools = fetch_all_tools("GOOGLESUPER")
    with open("googlesuper_tools_raw.json", "w") as f:
        json.dump(gs_tools, f, indent=2)
    gs_slim = extract_slim(gs_tools, "GOOGLESUPER")
    with open("googlesuper_tools_slim.json", "w") as f:
        json.dump(gs_slim, f, indent=2)
    print(f"\nSaved {len(gs_slim)} GOOGLESUPER tools to googlesuper_tools_slim.json")

    print("\n" + "=" * 60)
    print("Fetching GITHUB tools...")
    print("=" * 60)
    gh_tools = fetch_all_tools("GITHUB")
    with open("github_tools_raw.json", "w") as f:
        json.dump(gh_tools, f, indent=2)
    gh_slim = extract_slim(gh_tools, "GITHUB")
    with open("github_tools_slim.json", "w") as f:
        json.dump(gh_slim, f, indent=2)
    print(f"\nSaved {len(gh_slim)} GITHUB tools to github_tools_slim.json")

    print("\nAll done!")
