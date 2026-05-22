# 🔌 How to Add a Plugin

## Quick Start
Copy `example_page.py` → rename it → edit content → push to GitHub → redeploy!

## Plugin File Template

```python
"""
PLUGIN: my_plugin_name
======================
Short description of what this plugin does.
"""
from aiohttp import web

# Optional: appears as nav link on homepage
NAV_LINK = {"label": "🔥 My Page", "url": "/mypage"}

# Shows in bot's Plugin list
DESCRIPTION = "My awesome plugin"

# Your HTML page
MY_HTML = """<!DOCTYPE html>
<html><body>
  <h1>My Custom Page!</h1>
  <p>Edit plugins/my_plugin.py to change this.</p>
</body></html>"""

async def my_handler(request):
    return web.Response(text=MY_HTML, content_type="text/html")

def setup(ctx):
    # ctx.router   → add web routes
    # ctx.db       → access database
    # ctx.clients  → access Telegram clients
    # ctx.notify   → send message to owner
    # ctx.cfg      → read config.json values
    # ctx.save_db  → save database
    ctx.router.add_get("/mypage", my_handler)
```

## What You Can Do in a Plugin

| Thing | How |
|---|---|
| Add a webpage | `ctx.router.add_get("/path", handler)` |
| Add a POST API | `ctx.router.add_post("/api/x", handler)` |
| Read database | `ctx.db["users"]` |
| Notify owner | `await ctx.notify("message")` |
| Read config | `ctx.cfg("key", default)` |
| Add nav link | Set `NAV_LINK = {"label":"X","url":"/x"}` |

## To Disable a Plugin
Rename `myplugin.py` → `_myplugin.py` (underscore prefix = ignored)

## Big Changes You Can Add
- New login pages with different UI
- Admin dashboard with charts
- Webhook receiver for external services
- Scheduled job APIs
- Custom analytics pages
- Payment gateway pages
- Anything you can build with aiohttp!
