#!/usr/bin/env python3
"""
Advanced dependency graph builder for GOOGLESUPER and GITHUB tools.
Uses multi-layer analysis:
  1. Output field → Input param direct matching
  2. Semantic name similarity (normalized fuzzy matching)
  3. Contextual pattern rules (e.g., "list" tools feed "get/update/delete")
  4. Description-based NLP matching
  5. LLM via Claude (via OpenRouter) for complex cases
"""
import json
import re
import subprocess
import time
from pathlib import Path
from collections import defaultdict

OPENROUTER_KEY = "your_key"


def llm_call(prompt: str, system: str = "", max_tokens: int = 4000) -> str:
    """Call Claude Haiku via OpenRouter."""
    payload = {
        "model": "anthropic/claude-haiku-4-5",
        "max_tokens": max_tokens,
        "messages": [
            *([ {"role": "system", "content": system}] if system else []),
            {"role": "user", "content": prompt},
        ],
    }
    result = subprocess.run(
        [
            "curl", "-s",
            "https://openrouter.ai/api/v1/chat/completions",
            "-H", "Content-Type: application/json",
            "-H", f"Authorization: Bearer {OPENROUTER_KEY}",
            "-d", json.dumps(payload),
        ],
        capture_output=True, text=True, timeout=90,
    )
    if result.returncode != 0:
        raise RuntimeError(f"curl failed: {result.stderr}")
    data = json.loads(result.stdout)
    if "error" in data:
        raise RuntimeError(f"API error: {data['error']}")
    if "choices" not in data:
        raise RuntimeError(f"No choices in response: {data}")
    return data["choices"][0]["message"]["content"]


def normalize(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "_", s.lower())


def get_tool_action(name: str) -> str:
    """Extract action verb from tool name (list, get, create, update, delete, send, etc.)"""
    lname = name.lower()
    for action in ["list", "get", "fetch", "search", "query", "find",
                   "create", "add", "insert", "post", "send",
                   "update", "patch", "edit", "modify", "set",
                   "delete", "remove", "archive", "trash",
                   "upload", "download", "export", "import",
                   "reply", "forward", "move", "copy"]:
        if action in lname:
            return action
    return "other"


def get_tool_resource(name: str, prefix: str) -> str:
    """Extract the resource type from tool name."""
    short = name.replace(prefix + "_", "").lower()
    # Remove action verbs
    for action in ["list", "get", "create", "update", "delete", "add", "remove",
                   "send", "reply", "search", "fetch", "insert", "patch", "upload",
                   "download", "export", "import", "forward", "move", "copy",
                   "watch", "set", "modify", "edit", "query", "find", "archive"]:
        short = re.sub(rf"\b{action}\b_?", "", short).strip("_")
    return short


# ─── Layer 1: Output → Input field matching ──────────────────────────────

def layer1_field_matching(tools: list) -> list:
    """Direct field name matching between outputs and inputs."""
    deps = []
    seen = set()

    # Build output index: field_name -> [tool_names]
    output_index = defaultdict(list)
    for t in tools:
        for field_name, field_info in t.get("output_fields", {}).items():
            nf = normalize(field_name)
            if len(nf) > 3:  # skip trivial single-char fields
                output_index[nf].append(t["name"])

    for t in tools:
        t_name = t["name"]
        required = set(t.get("required_params", []))

        for param_name, param_info in t.get("params", {}).items():
            pn = normalize(param_name)
            if pn in output_index:
                for producer in output_index[pn]:
                    if producer == t_name:
                        continue
                    key = (producer, t_name, param_name)
                    if key in seen:
                        continue
                    seen.add(key)
                    is_required = param_name in required
                    deps.append({
                        "from": producer,
                        "to": t_name,
                        "param": param_name,
                        "reason": f"'{producer}' produces '{param_name}' which is {'required' if is_required else 'optional'} input for '{t_name}'",
                        "confidence": "high" if is_required else "medium",
                        "method": "field_match",
                    })

    return deps


# ─── Layer 2: CRUD pattern matching ──────────────────────────────────────

CRUD_PATTERNS = {
    # action → what it enables
    "list": ["get", "update", "delete", "patch", "edit", "remove", "archive"],
    "create": ["get", "update", "delete", "patch", "edit", "list", "add"],
    "get": ["update", "delete", "patch", "edit"],
    "search": ["get", "update", "delete"],
    "fetch": ["get", "update", "delete"],
    "upload": ["get", "download", "delete"],
    "send": ["get", "reply", "forward"],
}

def layer2_crud_patterns(tools: list, prefix: str) -> list:
    """Pattern: list_X → get/update/delete_X (same resource)."""
    deps = []
    seen = set()

    # Build resource index: resource → {action: tool_name}
    resource_index = defaultdict(dict)
    for t in tools:
        action = get_tool_action(t["name"])
        resource = get_tool_resource(t["name"], prefix)
        if resource:
            resource_index[resource][action] = t["name"]

    for resource, actions in resource_index.items():
        for src_action, src_tool in actions.items():
            if src_action not in CRUD_PATTERNS:
                continue
            for tgt_action in CRUD_PATTERNS[src_action]:
                tgt_tool = actions.get(tgt_action)
                if not tgt_tool or tgt_tool == src_tool:
                    continue
                key = (src_tool, tgt_tool, f"crud_{resource}")
                if key in seen:
                    continue
                seen.add(key)
                deps.append({
                    "from": src_tool,
                    "to": tgt_tool,
                    "param": f"{resource}_id",
                    "reason": f"'{src_action}' operation on '{resource}' provides ID for '{tgt_action}' operation",
                    "confidence": "medium",
                    "method": "crud_pattern",
                })

    return deps


# ─── Layer 3: Description NLP matching ───────────────────────────────────

# ID-like param patterns and what kind of tools produce them
ID_PRODUCERS = {
    r"thread[_\s]id": ["list_thread", "get_thread", "search_thread", "list_message"],
    r"message[_\s]id": ["list_message", "send_email", "get_message", "list_thread"],
    r"label[_\s]id": ["list_label", "create_label", "get_label"],
    r"draft[_\s]id": ["list_draft", "create_draft", "get_draft"],
    r"file[_\s]id": ["list_file", "upload_file", "create_file", "copy_file", "get_file"],
    r"folder[_\s]id": ["list_file", "create_folder", "get_folder"],
    r"calendar[_\s]id": ["list_calendar", "get_calendar", "create_calendar"],
    r"event[_\s]id": ["list_event", "create_event", "get_event"],
    r"spreadsheet[_\s]id": ["create_spreadsheet", "list_spreadsheet", "get_spreadsheet"],
    r"contact[_\s]id": ["list_contact", "create_contact", "search_contact", "get_contact"],
    r"issue[_\s]number": ["list_issue", "create_issue", "get_issue", "search_issue"],
    r"pull[_\s]number": ["list_pull", "create_pull", "get_pull"],
    r"comment[_\s]id": ["list_comment", "create_comment", "get_comment"],
    r"release[_\s]id": ["list_release", "create_release", "get_release"],
    r"workflow[_\s]id": ["list_workflow", "get_workflow"],
    r"run[_\s]id": ["list_workflow_run", "get_workflow_run", "trigger_workflow"],
    r"gist[_\s]id": ["list_gist", "create_gist", "get_gist"],
    r"artifact[_\s]id": ["list_artifact", "get_artifact"],
    r"team[_\s]slug": ["list_team", "create_team", "get_team"],
    r"branch[_\s]name|branch$": ["list_branch", "get_branch", "create_branch"],
    r"commit[_\s]sha|^sha$": ["list_commit", "get_commit", "create_commit"],
    r"tag[_\s]name": ["list_tag", "create_tag", "get_tag"],
    r"milestone[_\s]number": ["list_milestone", "create_milestone"],
    r"check[_\s]run[_\s]id": ["list_check_run", "get_check_run"],
    r"deployment[_\s]id": ["list_deployment", "create_deployment"],
    r"hook[_\s]id": ["list_hook", "create_hook", "get_hook"],
    r"key[_\s]id": ["list_key", "create_key"],
    r"runner[_\s]id": ["list_runner", "get_runner"],
    r"project[_\s]id": ["list_project", "create_project", "get_project"],
    r"drive[_\s]id": ["list_drive", "create_drive", "get_drive"],
    r"permission[_\s]id": ["list_permission", "create_permission"],
    r"revision[_\s]id": ["list_revision", "get_revision"],
    r"campaign[_\s]id": ["list_campaign", "create_campaign"],
    r"ad[_\s]account[_\s]id": ["list_ad_account", "get_ad_account"],
    r"customer[_\s]id": ["list_customer", "create_customer"],
    r"page[_\s]token": ["list_"],  # paginated list outputs a page_token
}


def layer3_nlp_patterns(tools: list) -> list:
    """Match params like 'thread_id' to tools that produce them by description."""
    deps = []
    seen = set()

    # Build a name-normalized index
    tool_name_lower = {t["name"].lower(): t["name"] for t in tools}

    def find_producers(pattern_keywords: list) -> list:
        """Find tools whose name contains any of the pattern keywords."""
        producers = []
        for kw in pattern_keywords:
            kw_parts = kw.replace("_", " ").split()
            for tl, tn in tool_name_lower.items():
                if all(part in tl for part in kw_parts):
                    producers.append(tn)
        return list(set(producers))

    for t in tools:
        t_name = t["name"]
        required = set(t.get("required_params", []))

        for param_name, param_info in t.get("params", {}).items():
            pn_lower = param_name.lower().replace("-", "_")

            for pattern, keywords in ID_PRODUCERS.items():
                if re.search(pattern, pn_lower):
                    producers = find_producers(keywords)
                    for producer in producers:
                        if producer == t_name:
                            continue
                        key = (producer, t_name, param_name)
                        if key in seen:
                            continue
                        seen.add(key)
                        is_req = param_name in required
                        deps.append({
                            "from": producer,
                            "to": t_name,
                            "param": param_name,
                            "reason": f"'{producer}' is a source for '{param_name}' required by '{t_name}'",
                            "confidence": "high" if is_req else "medium",
                            "method": "nlp_pattern",
                        })
                    break

    return deps


# ─── Layer 4: LLM analysis ───────────────────────────────────────────────

def layer4_llm(tools: list, prefix: str, existing_edges: set) -> list:
    """Use LLM to find complex dependencies not caught by rules."""
    deps = []

    # Focus LLM on important tools (high required-param count)
    important_tools = sorted(
        [t for t in tools if len(t.get("required_params", [])) > 0],
        key=lambda t: -len(t.get("required_params", [])),
    )[:60]  # top 60 most complex tools

    tool_index = {t["name"]: t for t in tools}
    all_tool_names = [t["name"] for t in tools]

    batch_size = 10
    for i in range(0, len(important_tools), batch_size):
        batch = important_tools[i:i + batch_size]
        batch_num = i // batch_size + 1
        total = (len(important_tools) + batch_size - 1) // batch_size
        print(f"    LLM batch {batch_num}/{total}...", flush=True)

        tool_descs = []
        for t in batch:
            req = t.get("required_params", [])
            props = t.get("params", {})
            req_details = {p: props.get(p, {}).get("description", "") for p in req[:6]}
            tool_descs.append(
                f"TOOL: {t['name']}\n"
                f"  Description: {t['description'][:150]}\n"
                f"  Required params: {json.dumps(req_details)}\n"
                f"  Optional params (first 5): {list(props.keys())[:5]}"
            )

        prompt = f"""You are an expert API dependency analyst for Composio's {prefix} toolkit.

Analyze these tools and find DEPENDENCY RELATIONSHIPS.
A dependency: Tool A → Tool B means "run A first, because A returns data that B needs as input".

TOOLS TO ANALYZE:
{chr(10).join(tool_descs)}

AVAILABLE TOOL NAMES (subset):
{json.dumps(all_tool_names[:100], indent=2)}

Rules:
- Only create dependencies where one tool's OUTPUT directly provides another tool's INPUT parameter
- "list_X" tools typically provide IDs for "get/update/delete_X" tools
- "create_X" tools provide IDs for subsequent operations on X
- Focus on REQUIRED parameters especially

Return ONLY a JSON array (no other text):
[
  {{
    "from": "EXACT_TOOL_NAME",
    "to": "EXACT_TOOL_NAME",
    "param": "exact_param_name",
    "reason": "short explanation under 80 chars",
    "confidence": "high"
  }}
]

Return empty array [] if no clear dependencies found."""

        try:
            resp = llm_call(prompt, max_tokens=2000)
            match = re.search(r"\[.*?\]", resp, re.DOTALL)
            if not match:
                continue
            raw_deps = json.loads(match.group())
            valid_names = set(all_tool_names)
            for d in raw_deps:
                if d.get("from") not in valid_names or d.get("to") not in valid_names:
                    continue
                key = (d["from"], d["to"], d.get("param", ""))
                if key in existing_edges:
                    continue
                existing_edges.add(key)
                d["method"] = "llm"
                deps.append(d)
            print(f"    → {len(raw_deps)} raw, {sum(1 for d in raw_deps if d.get('from') in valid_names)} valid", flush=True)
        except Exception as e:
            print(f"    LLM error: {e}", flush=True)
        time.sleep(0.3)

    return deps


# ─── Main ─────────────────────────────────────────────────────────────────

def build_graph(tools: list, prefix: str) -> dict:
    print(f"\n{'='*60}")
    print(f"Building {prefix} graph ({len(tools)} tools)")
    print(f"{'='*60}")

    all_deps = []
    seen_keys = set()

    def add_deps(new_deps: list, layer_name: str):
        added = 0
        for d in new_deps:
            key = (d["from"], d["to"], d.get("param", ""))
            if key not in seen_keys:
                seen_keys.add(key)
                all_deps.append(d)
                added += 1
        print(f"  [{layer_name}] Added {added} new deps (total: {len(all_deps)})")

    print("\n→ Layer 1: Direct field matching...")
    add_deps(layer1_field_matching(tools), "field_match")

    print("→ Layer 2: CRUD patterns...")
    add_deps(layer2_crud_patterns(tools, prefix), "crud_pattern")

    print("→ Layer 3: NLP patterns...")
    add_deps(layer3_nlp_patterns(tools), "nlp_pattern")

    print("→ Layer 4: LLM analysis...")
    try:
        llm_deps = layer4_llm(tools, prefix, seen_keys.copy())
        add_deps(llm_deps, "llm")
    except Exception as e:
        print(f"  LLM layer failed: {e}")

    # Build nodes
    nodes = []
    # Compute degrees from all_deps
    deg_in = defaultdict(int)
    deg_out = defaultdict(int)
    for d in all_deps:
        deg_out[d["from"]] += 1
        deg_in[d["to"]] += 1

    for t in tools:
        nodes.append({
            "id": t["name"],
            "displayName": t["displayName"],
            "description": t["description"][:200],
            "prefix": prefix,
            "paramCount": len(t.get("params", {})),
            "requiredCount": len(t.get("required_params", [])),
            "outputCount": len(t.get("output_fields", {})),
            "inDegree": deg_in[t["name"]],
            "outDegree": deg_out[t["name"]],
        })

    return {
        "nodes": nodes,
        "edges": all_deps,
        "stats": {
            "totalNodes": len(nodes),
            "totalEdges": len(all_deps),
            "byMethod": {
                "field_match": sum(1 for d in all_deps if d.get("method") == "field_match"),
                "crud_pattern": sum(1 for d in all_deps if d.get("method") == "crud_pattern"),
                "nlp_pattern": sum(1 for d in all_deps if d.get("method") == "nlp_pattern"),
                "llm": sum(1 for d in all_deps if d.get("method") == "llm"),
            },
            "byConfidence": {
                "high": sum(1 for d in all_deps if d.get("confidence") == "high"),
                "medium": sum(1 for d in all_deps if d.get("confidence") == "medium"),
                "low": sum(1 for d in all_deps if d.get("confidence") == "low"),
            }
        }
    }


if __name__ == "__main__":
    graphs = {}

    for toolkit, prefix in [("googlesuper", "GOOGLESUPER"), ("github", "GITHUB")]:
        slim_file = f"{toolkit}_tools_slim.json"
        if not Path(slim_file).exists():
            print(f"WARNING: {slim_file} not found!")
            continue

        with open(slim_file) as f:
            tools = json.load(f)

        graph = build_graph(tools, prefix)
        graphs[toolkit] = graph

        with open(f"{toolkit}_graph.json", "w") as f:
            json.dump(graph, f, indent=2)

        print(f"\n✓ {toolkit}_graph.json written")
        print(f"  Nodes: {graph['stats']['totalNodes']}")
        print(f"  Edges: {graph['stats']['totalEdges']}")
        print(f"  By method: {graph['stats']['byMethod']}")
        print(f"  By confidence: {graph['stats']['byConfidence']}")

    # Merge
    all_nodes = []
    all_edges = []
    for g in graphs.values():
        all_nodes.extend(g["nodes"])
        all_edges.extend(g["edges"])

    merged = {
        "nodes": all_nodes,
        "edges": all_edges,
        "stats": {
            "totalNodes": len(all_nodes),
            "totalEdges": len(all_edges),
            "googlesuper": graphs.get("googlesuper", {}).get("stats", {}),
            "github": graphs.get("github", {}).get("stats", {}),
        }
    }

    with open("dep_graph.json", "w") as f:
        json.dump(merged, f, indent=2)

    print(f"\n{'='*60}")
    print(f"✅ dep_graph.json written")
    print(f"   Total nodes: {len(all_nodes)}")
    print(f"   Total edges: {len(all_edges)}")
    print(f"{'='*60}")
