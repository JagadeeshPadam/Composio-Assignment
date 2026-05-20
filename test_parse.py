#!/usr/bin/env python3
import json, sys
d = json.load(sys.stdin)
items = d.get("items", [])
print(f"pages: {d.get('totalPages')}, items: {len(items)}")
if items:
    print("First item name:", items[0]["name"])
