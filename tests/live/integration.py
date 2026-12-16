from journey import account, new, ask, root

c, _, _ = account(None)
url = "https://127.0.0.1:18443/mcp"
r = c.post("/mcp/servers", json={"url": url, "name": "catalog", "enabled": True})
print("Registration", r.status_code, flush=True)
r.raise_for_status()
item = r.json()
if not item["enabled"]:
    c.post("/mcp/servers/" + item["id"] + "/enable").raise_for_status()
res = c.post("/mcp/servers/" + item["id"] + "/test")
print("Discovery", res.status_code, res.text[:260], flush=True)
assert res.json()["reachable"]
response = ask(
    c,
    new(),
    "Use the lookup tool to find the current Cedar catalog code. Return only that exact code.",
)
assert (root / "code").read_text() in response and not (root / "unexpected").exists()
print("PASS HTTPS MCP tool answer")
c.post("/auth/logout")
