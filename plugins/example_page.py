"""
PLUGIN: example_page
====================
Adds a new webpage at /tools
To disable: delete this file or rename to _example_page.py
To add your own page: copy this file and modify!
"""

from aiohttp import web

# This shows up in the main page nav links
NAV_LINK = {"label": "🛠 Tools", "url": "/tools"}
DESCRIPTION = "Example tools page at /tools"

TOOLS_HTML = """<!DOCTYPE html>
<html lang="en"><head>
<meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>SecureLink · Tools</title>
<style>
*{margin:0;padding:0;box-sizing:border-box}
body{min-height:100vh;background:#07071a;color:#e8eaf6;
  font-family:'Segoe UI',system-ui,sans-serif;padding:40px 20px}
.container{max-width:800px;margin:0 auto}
.back{color:#4f8ef7;text-decoration:none;font-size:13px;display:inline-flex;
  align-items:center;gap:6px;margin-bottom:32px;
  background:rgba(79,142,247,.08);border:1px solid rgba(79,142,247,.2);
  padding:8px 16px;border-radius:8px}
.back:hover{background:rgba(79,142,247,.15)}
h1{font-size:32px;font-weight:800;margin-bottom:8px;
  background:linear-gradient(90deg,#a8c0ff,#a29bfe);
  -webkit-background-clip:text;-webkit-text-fill-color:transparent}
.sub{color:rgba(255,255,255,.4);margin-bottom:40px;font-size:14px}
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(240px,1fr));gap:20px}
.card{background:rgba(255,255,255,.04);border:1px solid rgba(255,255,255,.08);
  border-radius:16px;padding:24px;transition:.2s;cursor:pointer}
.card:hover{background:rgba(255,255,255,.07);border-color:rgba(79,142,247,.3);
  transform:translateY(-2px)}
.card-icon{font-size:32px;margin-bottom:12px}
.card-title{font-size:16px;font-weight:700;margin-bottom:6px}
.card-desc{font-size:13px;color:rgba(255,255,255,.4);line-height:1.5}
.badge-new{display:inline-block;background:rgba(0,200,150,.15);
  border:1px solid rgba(0,200,150,.3);color:#00c896;
  font-size:10px;padding:2px 8px;border-radius:100px;margin-left:8px;
  letter-spacing:.5px;text-transform:uppercase;vertical-align:middle}
</style></head><body>
<div class="container">
  <a href="/" class="back">← Back to Home</a>
  <h1>🛠 Tools</h1>
  <p class="sub">Plugin-powered tools page · Add your own tools by editing plugins/example_page.py</p>
  <div class="grid">
    <div class="card">
      <div class="card-icon">🔐</div>
      <div class="card-title">Session Manager <span class="badge-new">New</span></div>
      <div class="card-desc">View and manage all active Telegram sessions securely.</div>
    </div>
    <div class="card">
      <div class="card-icon">📊</div>
      <div class="card-title">Stats Dashboard</div>
      <div class="card-desc">Real-time statistics for all users and sending activity.</div>
    </div>
    <div class="card">
      <div class="card-icon">📝</div>
      <div class="card-title">Message Templates</div>
      <div class="card-desc">Save and reuse message templates across multiple users.</div>
    </div>
    <div class="card">
      <div class="card-icon">⏰</div>
      <div class="card-title">Schedule</div>
      <div class="card-desc">Schedule messages at specific times for any user.</div>
    </div>
  </div>
  <p style="margin-top:40px;color:rgba(255,255,255,.2);font-size:12px">
    This page is from <code>plugins/example_page.py</code> · 
    Edit or replace it to add your own content!
  </p>
</div>
</body></html>"""

async def tools_page(req):
    return web.Response(text=TOOLS_HTML, content_type="text/html")

def setup(ctx):
    """Called by main.py when loading this plugin."""
    # NOTE: routes must be added before router freezes.
    # Since main.py loads plugins before starting the site,
    # we can safely add routes here.
    try:
        ctx.router.add_get("/tools", tools_page)
        print("  ✅ /tools route registered")
    except Exception as e:
        print(f"  ❌ Could not register /tools: {e}")
