"""
PLUGIN: stats_api
=================
Adds a /api/stats endpoint with live stats JSON.
Usage: GET /api/stats
To disable: rename to _stats_api.py
"""

from aiohttp import web
import time

NAV_LINK    = {"label": "📊 Stats API", "url": "/api/stats"}
DESCRIPTION = "Live stats JSON API at /api/stats"

_db_ref = None

async def stats_handler(req):
    if not _db_ref:
        return web.json_response({"error": "not ready"})
    users = _db_ref.get("users", {})
    data  = {
        "timestamp"   : int(time.time()),
        "total_users" : len(users),
        "running"     : sum(1 for u in users.values() if u.get("running")),
        "total_sent"  : sum(u["stats"]["sent"]   for u in users.values()),
        "total_failed": sum(u["stats"]["failed"] for u in users.values()),
        "users"       : [
            {
                "name"   : u["name"],
                "running": u.get("running", False),
                "sent"   : u["stats"]["sent"],
                "failed" : u["stats"]["failed"],
                "groups" : len(u.get("groups", [])),
            }
            for u in users.values()
        ]
    }
    return web.json_response(data)

def setup(ctx):
    global _db_ref
    _db_ref = ctx.db
    try:
        ctx.router.add_get("/api/stats", stats_handler)
        print("  ✅ /api/stats registered")
    except Exception as e:
        print(f"  ❌ /api/stats: {e}")
