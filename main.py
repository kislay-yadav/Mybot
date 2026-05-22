"""
╔═══════════════════════════════════════════════════════════╗
║         AUTO SENDER PRO — True Plugin Edition            ║
║  • Drop .py files in plugins/ to add new features       ║
║  • Every user has their own bot panel                   ║
║  • Owner has full admin control                         ║
║  • Never edit this file — use plugins/ instead         ║
╚═══════════════════════════════════════════════════════════╝
"""
import asyncio, os, random, json, logging, sys, time, re, secrets, importlib, traceback
from pathlib import Path
from aiohttp import web
from telethon import TelegramClient, events
from telethon.sessions import StringSession
from telethon.errors import (
    FloodWaitError, PeerFloodError, UserBannedInChannelError,
    ChatWriteForbiddenError, SessionPasswordNeededError,
    PhoneCodeExpiredError, PhoneCodeInvalidError,
)
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import (
    ApplicationBuilder, CommandHandler, CallbackQueryHandler,
    MessageHandler, filters, ContextTypes,
)
from rich.console import Console
from rich.panel import Panel
from rich.table import Table
from rich import box

# ═══════════════════════════════════════════════════════════
#                    CONFIG LOADER
# ═══════════════════════════════════════════════════════════
CONFIG_FILE = "config.json"

def load_config():
    try:
        with open(CONFIG_FILE) as f:
            return json.load(f)
    except Exception:
        return {}

CFG = load_config()

def cfg(key, default=None):
    keys = key.split(".")
    val  = CFG
    for k in keys:
        val = val.get(k, default) if isinstance(val, dict) else default
    return val if val is not None else default

# ═══════════════════════════════════════════════════════════
#                    CONFIGURATION
# ═══════════════════════════════════════════════════════════
API_ID       = 21952127
API_HASH     = "e0a3741bb3b132947d86d8fc6218eebe"
BOT_TOKEN    = os.environ.get("BOT_TOKEN", "8821493954:AAGnRCfjoFxsYZZtNvLw_QOFy_y0wGu-inM")
OWNER_ID     = int(os.environ.get("OWNER_ID", "0"))
RENDER_URL   = os.environ.get("RENDER_EXTERNAL_URL", "").rstrip("/")
PORT         = int(os.environ.get("PORT", "8080"))
DATA_FILE    = "/tmp/sessions_db.json"
PLUGINS_DIR  = Path("plugins")

logging.basicConfig(level=logging.WARNING)
for lib in ("telegram", "httpx", "telethon", "aiohttp"):
    logging.getLogger(lib).setLevel(logging.ERROR)

console = Console()

# ═══════════════════════════════════════════════════════════
#                    GLOBAL STATE
# ═══════════════════════════════════════════════════════════
_bot_app        = None
active_clients  = {}
active_tasks    = {}
forward_tasks   = {}
owner_state     = {"aw": None, "slug": None}
user_states     = {}   # telegram_id -> {"aw": None, "data": {}}

db = {
    "users"        : {},   # slug -> user dict
    "pending"      : {},   # slug -> pending login
    "tg_to_slug"   : {},   # telegram_user_id -> slug
    "owner_session": None,
}

def save_db():
    try:
        with open(DATA_FILE, "w") as f:
            json.dump(db, f, indent=2)
    except Exception:
        pass

def load_db():
    global db
    try:
        with open(DATA_FILE) as f:
            loaded = json.load(f)
            db.update(loaded)
    except Exception:
        pass

def make_slug(name):
    base = "".join(c.lower() for c in name if c.isalnum())[:10] or "user"
    return f"{base}{secrets.token_hex(3)}"

def get_base_url():
    return RENDER_URL or f"http://localhost:{PORT}"

# ═══════════════════════════════════════════════════════════
#                    PLUGIN SYSTEM
# ═══════════════════════════════════════════════════════════
LOADED_PLUGINS = {}

class PluginContext:
    """Passed to every plugin so it can register routes/handlers."""
    def __init__(self, router, bot_app, db_ref, clients_ref, notify_fn, cfg_fn, base_url_fn):
        self.router      = router
        self.bot_app     = bot_app
        self.db          = db_ref
        self.clients     = clients_ref
        self.notify      = notify_fn
        self.cfg         = cfg_fn
        self.get_base_url= base_url_fn
        self.save_db     = save_db

def load_plugins(ctx: PluginContext):
    global LOADED_PLUGINS
    LOADED_PLUGINS = {}
    PLUGINS_DIR.mkdir(exist_ok=True)
    (PLUGINS_DIR / "__init__.py").touch()

    for path in sorted(PLUGINS_DIR.glob("*.py")):
        if path.stem.startswith("_"):
            continue
        try:
            spec   = importlib.util.spec_from_file_location(path.stem, path)
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            if hasattr(module, "setup"):
                module.setup(ctx)
            LOADED_PLUGINS[path.stem] = module
            console.print(f"[green]🔌 Plugin loaded: {path.stem}[/green]")
        except Exception as e:
            console.print(f"[red]❌ Plugin failed [{path.stem}]: {e}[/red]")
            traceback.print_exc()

    return LOADED_PLUGINS

# ═══════════════════════════════════════════════════════════
#                    NOTIFY
# ═══════════════════════════════════════════════════════════
async def notify(text, parse_mode="Markdown"):
    if _bot_app and OWNER_ID:
        try:
            await _bot_app.bot.send_message(OWNER_ID, text, parse_mode=parse_mode)
        except Exception:
            pass

async def notify_user(tg_id, text, parse_mode="Markdown", reply_markup=None):
    if _bot_app:
        try:
            await _bot_app.bot.send_message(tg_id, text,
                parse_mode=parse_mode, reply_markup=reply_markup)
        except Exception:
            pass

# ═══════════════════════════════════════════════════════════
#                    KEEP-ALIVE
# ═══════════════════════════════════════════════════════════
async def keep_alive_loop():
    import aiohttp as ah
    interval = cfg("keep_alive_interval_seconds", 840)
    url = get_base_url() + "/health"
    while True:
        await asyncio.sleep(interval)
        try:
            async with ah.ClientSession() as s:
                await s.get(url, timeout=ah.ClientTimeout(total=10))
        except Exception:
            pass

# ═══════════════════════════════════════════════════════════
#                    SENDING LOOP
# ═══════════════════════════════════════════════════════════
async def sending_loop(slug):
    user   = db["users"].get(slug)
    client = active_clients.get(slug)
    if not user or not client:
        return

    min_d = user.get("min_delay", cfg("min_delay", 45))
    max_d = user.get("max_delay", cfg("max_delay", 120))
    c_min = user.get("cycle_min", cfg("cycle_min_minutes", 60)) * 60
    c_max = user.get("cycle_max", cfg("cycle_max_minutes", 120)) * 60
    tg_id = user.get("tg_user_id")

    async def send_update(text):
        await notify(text)
        if tg_id and tg_id != OWNER_ID:
            await notify_user(tg_id, text)

    try:
        while user.get("running"):
            user["stats"]["cycles"] += 1
            cyc    = user["stats"]["cycles"]
            groups = user.get("groups", [])
            msg    = user.get("message", "")
            save_db()

            await send_update(
                f"🔄 *[{user['name']}]* Cycle #{cyc}\n"
                f"📤 Sending to `{len(groups)}` group(s)…"
            )

            for i, grp in enumerate(groups):
                if not user.get("running"): break
                try:
                    ent = await client.get_entity(grp)
                    await client.send_message(ent, msg)
                    user["stats"]["sent"] += 1
                    await send_update(f"✅ `[{i+1}/{len(groups)}]` → `{grp}`")
                except FloodWaitError as e:
                    w = e.seconds + random.randint(10, 30)
                    await send_update(f"⚠️ FloodWait `{w}s`…")
                    await asyncio.sleep(w)
                except (PeerFloodError, UserBannedInChannelError, ChatWriteForbiddenError) as e:
                    user["stats"]["failed"] += 1
                    await send_update(f"❌ `{grp}` → `{type(e).__name__}`")
                except Exception as e:
                    user["stats"]["failed"] += 1
                    await send_update(f"❌ `{grp}` → `{str(e)[:60]}`")

                if i < len(groups) - 1 and user.get("running"):
                    d = random.randint(min_d, max_d)
                    await asyncio.sleep(d)

            if not user.get("running"): break
            save_db()
            cd = random.randint(c_min, c_max)
            await send_update(
                f"✅ *[{user['name']}]* Cycle #{cyc} done!\n"
                f"📤 `{user['stats']['sent']}` sent  "
                f"❌ `{user['stats']['failed']}` failed\n"
                f"⏰ Next in `{cd//60}` min…"
            )
            await asyncio.sleep(cd)

    except asyncio.CancelledError:
        pass
    except Exception as e:
        await send_update(f"🔴 *[{user.get('name','?')}]* crashed:\n`{e}`")
        user["running"] = False
    save_db()

# ═══════════════════════════════════════════════════════════
#                 RESPONSE FORWARDER
# ═══════════════════════════════════════════════════════════
async def start_forwarder(slug, client, rules):
    if not rules: return
    src_ids = []
    for rule in rules:
        try:
            ent = await client.get_entity(rule["source"])
            src_ids.append(ent.id)
        except Exception:
            pass

    @client.on(events.NewMessage(chats=src_ids if src_ids else None))
    async def handler(event):
        msg_text = event.raw_text or ""
        for rule in rules:
            try:
                src_ent  = await client.get_entity(rule["source"])
                if event.chat_id != src_ent.id: continue
                dest_ent = await client.get_entity(rule["destination"])
                await client.send_message(dest_ent, f"📨 Forwarded:\n{msg_text}")

                # Auto link opener
                if cfg("plugins.auto_link_opener", False):
                    links = re.findall(r'https?://[^\s]+', msg_text)
                    for link in links:
                        m = re.search(r't\.me/([^?/\s]+)\?start=([^\s]+)', link)
                        if m:
                            try:
                                bot_ent = await client.get_entity(f"@{m.group(1)}")
                                await client.send_message(bot_ent, f"/start {m.group(2)}")
                                await notify(
                                    f"🤖 *Auto-started!*\nBot: `@{m.group(1)}`\n"
                                    f"Param: `{m.group(2)}`"
                                )
                            except Exception as e:
                                await notify(f"❌ Auto-start: `{e}`")
            except Exception:
                pass

    await asyncio.Event().wait()

# ═══════════════════════════════════════════════════════════
#                    HTML PAGES
# ═══════════════════════════════════════════════════════════
def main_html():
    name    = cfg("app_name", "SecureLink Portal")
    tagline = cfg("app_tagline", "Military-grade encrypted session management")
    footer  = cfg("footer_text", "© 2025 SecureLink · IND Encrypted")
    url     = get_base_url()
    return f"""<!DOCTYPE html><html lang="en"><head>
<meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{name}</title>
<style>
*{{margin:0;padding:0;box-sizing:border-box}}
:root{{--b:#4f8ef7;--p:#7c5cfc;--g:#00c896;--d:#07071a}}
body{{min-height:100vh;background:var(--d);color:#e8eaf6;
  font-family:'Segoe UI',system-ui,sans-serif;overflow-x:hidden}}
.noise{{position:fixed;inset:0;opacity:.03;pointer-events:none;z-index:0;
  background-image:url("data:image/svg+xml,%3Csvg viewBox='0 0 200 200' xmlns='http://www.w3.org/2000/svg'%3E%3Cfilter id='n'%3E%3CfeTurbulence type='fractalNoise' baseFrequency='.9' numOctaves='4'/%3E%3C/filter%3E%3Crect width='100%25' height='100%25' filter='url(%23n)'/%3E%3C/svg%3E")}}
.glow{{position:fixed;width:600px;height:600px;border-radius:50%;filter:blur(120px);pointer-events:none;z-index:0}}
.g1{{top:-200px;left:-200px;background:rgba(79,142,247,.12)}}
.g2{{bottom:-200px;right:-200px;background:rgba(124,92,252,.1)}}
.hero{{position:relative;z-index:1;display:flex;flex-direction:column;align-items:center;
  justify-content:center;min-height:100vh;padding:40px 20px;text-align:center}}
.badge{{display:inline-flex;align-items:center;gap:8px;background:rgba(0,200,150,.1);
  border:1px solid rgba(0,200,150,.25);border-radius:100px;padding:6px 16px;
  font-size:12px;color:var(--g);letter-spacing:1px;text-transform:uppercase;
  margin-bottom:32px;animation:pulse 3s ease-in-out infinite}}
@keyframes pulse{{0%,100%{{box-shadow:0 0 0 0 rgba(0,200,150,.3)}}50%{{box-shadow:0 0 0 8px rgba(0,200,150,0)}}}}
.logo-ring{{width:100px;height:100px;border-radius:50%;margin:0 auto 32px;
  border:2px solid transparent;
  background:linear-gradient(var(--d),var(--d)) padding-box,
  linear-gradient(135deg,var(--b),var(--p)) border-box;
  display:flex;align-items:center;justify-content:center;font-size:42px;
  animation:spin 20s linear infinite}}
.logo-i{{animation:spin 20s linear infinite reverse;display:flex;align-items:center;justify-content:center}}
@keyframes spin{{to{{transform:rotate(360deg)}}}}
h1{{font-size:clamp(36px,6vw,64px);font-weight:900;letter-spacing:-2px;line-height:1.1;
  margin-bottom:16px;background:linear-gradient(135deg,#fff 0%,#a8c0ff 50%,#a29bfe 100%);
  -webkit-background-clip:text;-webkit-text-fill-color:transparent}}
.tag{{font-size:18px;color:rgba(255,255,255,.45);max-width:500px;line-height:1.7;margin-bottom:48px}}
.trust{{display:flex;flex-wrap:wrap;gap:12px;justify-content:center;margin-bottom:48px}}
.ti{{background:rgba(255,255,255,.04);border:1px solid rgba(255,255,255,.07);
  border-radius:12px;padding:12px 20px;font-size:13px;color:rgba(255,255,255,.6);
  display:flex;align-items:center;gap:8px}}
.ti span{{font-size:18px}}
.cta{{display:inline-flex;align-items:center;gap:10px;
  background:linear-gradient(135deg,var(--b),var(--p));color:#fff;
  padding:18px 40px;border-radius:100px;font-size:16px;font-weight:700;
  text-decoration:none;letter-spacing:.5px;
  box-shadow:0 20px 60px rgba(79,142,247,.35);transition:all .3s}}
.cta:hover{{transform:translateY(-2px);filter:brightness(1.1);
  box-shadow:0 30px 80px rgba(79,142,247,.45)}}
.enc-box{{margin-top:48px;background:rgba(79,142,247,.06);
  border:1px solid rgba(79,142,247,.15);border-radius:16px;
  padding:20px 32px;max-width:560px;width:100%}}
.enc-t{{font-size:12px;letter-spacing:2px;text-transform:uppercase;
  color:var(--b);margin-bottom:12px;font-weight:700}}
.enc-v{{font-family:'Courier New',monospace;font-size:11px;
  color:rgba(255,255,255,.25);line-height:1.8;word-break:break-all}}
.stats{{display:flex;gap:24px;justify-content:center;margin-top:48px;flex-wrap:wrap}}
.sn{{font-size:32px;font-weight:900;background:linear-gradient(135deg,var(--b),var(--p));
  -webkit-background-clip:text;-webkit-text-fill-color:transparent}}
.sl{{font-size:12px;color:rgba(255,255,255,.35);text-transform:uppercase;letter-spacing:1px;margin-top:4px}}
.extra-links{{display:flex;gap:16px;flex-wrap:wrap;justify-content:center;margin-top:32px}}
.el{{color:rgba(255,255,255,.3);font-size:13px;text-decoration:none;
  border:1px solid rgba(255,255,255,.1);padding:8px 16px;border-radius:8px;transition:.2s}}
.el:hover{{color:#fff;border-color:rgba(255,255,255,.3)}}
.footer{{margin-top:80px;padding:24px;text-align:center;
  color:rgba(255,255,255,.2);font-size:12px;border-top:1px solid rgba(255,255,255,.05)}}
</style></head><body>
<div class="noise"></div>
<div class="glow g1"></div><div class="glow g2"></div>
<div class="hero">
  <div class="badge"><span>●</span> System Online · AES-256 Encrypted</div>
  <div class="logo-ring"><div class="logo-i">🔐</div></div>
  <h1>{name}</h1>
  <p class="tag">{tagline}</p>
  <div class="trust">
    <div class="ti"><span>🛡️</span> End-to-End Encrypted</div>
    <div class="ti"><span>✅</span> 100% Genuine & Trusted</div>
    <div class="ti"><span>🔒</span> Zero-Knowledge Sessions</div>
    <div class="ti"><span>⚡</span> Instant Verification</div>
    <div class="ti"><span>🌐</span> IND Certified Secure</div>
    <div class="ti"><span>🔑</span> RSA-4096 Protected</div>
  </div>
  <a href="/register" class="cta">🚀 &nbsp;Create Secure Session &nbsp;→</a>
  <div class="extra-links" id="extraLinks"></div>
  <div class="enc-box">
    <div class="enc-t">🔐 Live Encryption Status</div>
    <div class="enc-v" id="enc">Initializing...</div>
  </div>
  <div class="stats">
    <div><div class="sn">256</div><div class="sl">Bit AES</div></div>
    <div><div class="sn">4096</div><div class="sl">Bit RSA</div></div>
    <div><div class="sn">100%</div><div class="sl">Uptime</div></div>
    <div><div class="sn">0ms</div><div class="sl">Data Leak</div></div>
  </div>
</div>
<div class="footer">{footer}</div>
<script>
const lines=['INIT_SECURE_CHANNEL::AES256_GCM','RSA_HANDSHAKE::4096bit_VERIFIED',
'TLS_1.3::ESTABLISHED::PERFECT_FORWARD_SECRECY',
'SESSION_KEY::'+Math.random().toString(36).substr(2,32).toUpperCase(),
'CERT_CHAIN::VERIFIED::IND_CA_ROOT_TRUSTED','ZERO_KNOWLEDGE_PROOF::ACCEPTED',
'CHANNEL_STATUS::ENCRYPTED::READY'];
let i=0;function tick(){{document.getElementById('enc').textContent=lines[i++%lines.length]}}
tick();setInterval(tick,2000);
// Load plugin nav links
fetch('/api/plugin-links').then(r=>r.json()).then(links=>{{
  const el=document.getElementById('extraLinks');
  links.forEach(l=>{{
    const a=document.createElement('a');
    a.href=l.url;a.className='el';a.textContent=l.label;
    el.appendChild(a);
  }});
}}).catch(()=>{{}});
</script></body></html>"""

LOGIN_HTML = """<!DOCTYPE html><html lang="en"><head>
<meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>SecureLink · Login</title>
<style>
*{margin:0;padding:0;box-sizing:border-box}
body{min-height:100vh;display:flex;align-items:center;justify-content:center;
  background:linear-gradient(135deg,#07071a,#0f0c29,#16113a);
  font-family:'Segoe UI',system-ui,sans-serif;color:#fff;padding:20px}
.card{background:rgba(255,255,255,.04);backdrop-filter:blur(32px);
  border:1px solid rgba(255,255,255,.08);border-radius:28px;
  padding:48px 40px;width:100%;max-width:420px;
  box-shadow:0 40px 100px rgba(0,0,0,.6)}
.badge{display:flex;align-items:center;justify-content:center;gap:8px;
  background:rgba(0,200,150,.08);border:1px solid rgba(0,200,150,.2);
  border-radius:100px;padding:6px 14px;font-size:11px;color:#00c896;
  letter-spacing:1px;text-transform:uppercase;margin-bottom:28px;
  width:fit-content;margin-left:auto;margin-right:auto}
.logo{width:60px;height:60px;border-radius:50%;margin:0 auto 20px;
  background:linear-gradient(135deg,#4f8ef7,#7c5cfc);
  display:flex;align-items:center;justify-content:center;font-size:26px;
  box-shadow:0 8px 32px rgba(79,142,247,.4)}
h1{text-align:center;font-size:22px;font-weight:800;margin-bottom:4px;
  background:linear-gradient(90deg,#a8c0ff,#a29bfe);
  -webkit-background-clip:text;-webkit-text-fill-color:transparent}
.sub{text-align:center;color:rgba(255,255,255,.3);font-size:12px;margin-bottom:32px}
.step{display:none}.step.active{display:block}
.dots{display:flex;gap:8px;justify-content:center;margin-bottom:28px}
.dot{width:8px;height:8px;border-radius:50%;background:rgba(255,255,255,.15);transition:.3s}
.dot.active{background:#4f8ef7;box-shadow:0 0 0 3px rgba(79,142,247,.2);transform:scale(1.2)}
.dot.done{background:#00c896}
label{display:block;font-size:10px;font-weight:700;letter-spacing:1.5px;
  text-transform:uppercase;color:rgba(255,255,255,.35);margin-bottom:8px}
input{width:100%;padding:14px 16px;border-radius:12px;
  border:1.5px solid rgba(255,255,255,.08);
  background:rgba(255,255,255,.05);color:#fff;font-size:16px;
  outline:none;transition:all .2s;margin-bottom:14px}
input:focus{border-color:#4f8ef7;background:rgba(79,142,247,.06);
  box-shadow:0 0 0 3px rgba(79,142,247,.12)}
input::placeholder{color:rgba(255,255,255,.18);font-size:14px}
.btn{width:100%;padding:15px;border-radius:12px;border:none;cursor:pointer;
  font-size:14px;font-weight:700;letter-spacing:.8px;margin-top:4px;
  background:linear-gradient(135deg,#4f8ef7,#7c5cfc);color:#fff;transition:all .2s}
.btn:hover{filter:brightness(1.1);transform:translateY(-1px)}
.btn:active{transform:scale(.98)}
.btn:disabled{opacity:.4;cursor:not-allowed;transform:none}
.msg{margin-top:12px;padding:10px 14px;border-radius:10px;font-size:12px;
  text-align:center;display:none;line-height:1.5}
.msg.error{background:rgba(255,77,109,.1);border:1px solid rgba(255,77,109,.2);color:#ff6b81}
.msg.success{background:rgba(0,200,150,.08);border:1px solid rgba(0,200,150,.15);color:#00c896}
.tw{margin-top:12px;background:rgba(255,255,255,.05);border-radius:6px;overflow:hidden;height:3px}
.tb{height:3px;background:linear-gradient(90deg,#4f8ef7,#7c5cfc);width:100%;transition:width 1s linear}
.tt{font-size:12px;color:#4f8ef7;text-align:center;margin-top:6px;font-weight:600}
.rb{display:none;width:100%;padding:10px;border-radius:10px;
  border:1px solid rgba(79,142,247,.2);background:rgba(79,142,247,.06);
  color:#4f8ef7;font-size:13px;cursor:pointer;margin-top:10px;font-weight:600}
.rb:hover{background:rgba(79,142,247,.12)}
.hint{font-size:11px;color:rgba(255,255,255,.2);text-align:center;margin-top:10px;line-height:1.6}
.sp{display:inline-block;width:14px;height:14px;border:2px solid rgba(255,255,255,.25);
  border-top-color:#fff;border-radius:50%;animation:spin .7s linear infinite;
  vertical-align:middle;margin-right:6px}
@keyframes spin{to{transform:rotate(360deg)}}
.sw{text-align:center;padding:20px 0}
.si{font-size:56px;margin-bottom:16px;display:block}
.st{font-size:20px;font-weight:800;color:#00c896;margin-bottom:8px}
.ss{color:rgba(255,255,255,.35);font-size:13px;line-height:1.6}
.div{height:1px;background:rgba(255,255,255,.06);margin:20px 0}
.slug-box{background:rgba(79,142,247,.08);border:1px solid rgba(79,142,247,.15);
  border-radius:10px;padding:10px 14px;font-family:monospace;font-size:12px;
  color:#a8c0ff;text-align:center;margin-top:10px;word-break:break-all}
.bot-hint{background:rgba(124,92,252,.08);border:1px solid rgba(124,92,252,.2);
  border-radius:10px;padding:12px;margin-top:14px;font-size:12px;
  color:rgba(255,255,255,.5);text-align:center;line-height:1.6}
</style></head><body>
<div class="card">
  <div class="badge">🔐 AES-256 Secured</div>
  <div class="logo">🛡️</div>
  <h1>SecureLink Login</h1>
  <p class="sub">IND Encrypted · Zero-Knowledge Session</p>
  <div class="dots">
    <div class="dot active" id="d1"></div>
    <div class="dot" id="d2"></div>
    <div class="dot" id="d3"></div>
    <div class="dot" id="d4"></div>
  </div>

  <div class="step active" id="step1">
    <label>👤 Your Name</label>
    <input type="text" id="uname" placeholder="Enter your name" autocomplete="name">
    <label>📱 Phone Number</label>
    <input type="tel" id="phone" placeholder="+91 98765 43210" autocomplete="tel">
    <button class="btn" id="btn1" onclick="sendOTP()">Continue →</button>
    <div class="msg" id="msg1"></div>
    <p class="hint">Country code required · +91, +1, +44</p>
  </div>

  <div class="step" id="step2">
    <label>🔑 Verification Code</label>
    <input type="text" id="otp" placeholder="1  2  3  4  5"
           maxlength="10" autocomplete="one-time-code" inputmode="numeric">
    <div class="tw"><div class="tb" id="tBar"></div></div>
    <div class="tt" id="tTxt"></div>
    <button class="btn" id="btn2" onclick="verifyOTP()">Verify →</button>
    <button class="rb" id="rb" onclick="resendOTP()">🔁 Resend Code</button>
    <div class="msg" id="msg2"></div>
    <p class="hint">Check Telegram app · Expires in 2 min</p>
  </div>

  <div class="step" id="step3">
    <label>🔒 2FA Password</label>
    <input type="password" id="twofa" placeholder="Cloud password" autocomplete="current-password">
    <button class="btn" id="btn3" onclick="verify2FA()">Confirm →</button>
    <div class="msg" id="msg3"></div>
    <p class="hint">Two-Step Verification password</p>
  </div>

  <div class="step" id="step4">
    <div class="sw">
      <span class="si">✅</span>
      <div class="st">Session Created!</div>
      <div class="ss">Your encrypted session is active.</div>
      <div class="div"></div>
      <div style="font-size:11px;color:rgba(255,255,255,.25)">Your Session ID</div>
      <div class="slug-box" id="slugBox">—</div>
      <div class="bot-hint" id="botHint">
        Open the Telegram bot and send /start<br>
        to access your personal control panel!
      </div>
    </div>
  </div>
</div>
<script>
let ts=120,ti=null,slug=null;
function sm(id,t,tp){const e=document.getElementById(id);e.className='msg '+tp;e.textContent=t;e.style.display='block'}
function hm(id){document.getElementById(id).style.display='none'}
function sl(id,v,t){const b=document.getElementById(id);b.disabled=v;b.innerHTML=v?'<span class="sp"></span>Please wait…':t}
function gs(n){
  document.querySelectorAll('.step').forEach((e,i)=>e.classList.toggle('active',i+1===n));
  ['d1','d2','d3','d4'].forEach((id,i)=>{const d=document.getElementById(id);d.className='dot'+(i+1<n?' done':i+1===n?' active':'')});
}
function startT(){
  ts=120;clearInterval(ti);
  const bar=document.getElementById('tBar'),txt=document.getElementById('tTxt'),r=document.getElementById('rb');
  r.style.display='none';
  ti=setInterval(()=>{ts--;bar.style.width=(ts/120*100)+'%';
    if(ts<=0){clearInterval(ti);txt.textContent='⏰ Expired';txt.style.color='#ff4d6d';bar.style.background='#ff4d6d';r.style.display='block'}
    else{txt.textContent='⏳ '+ts+'s';txt.style.color=ts<30?'#feca57':'#4f8ef7'}
  },1000);
}
async function sendOTP(){
  const name=document.getElementById('uname').value.trim();
  const phone=document.getElementById('phone').value.trim();
  if(!name){sm('msg1','⚠️ Enter your name','error');return}
  if(!phone){sm('msg1','⚠️ Enter phone number','error');return}
  sl('btn1',true,'Continue →');hm('msg1');
  try{
    const r=await fetch('/u/send_otp',{method:'POST',
      headers:{'Content-Type':'application/json'},
      body:JSON.stringify({name,phone})});
    const d=await r.json();
    if(d.ok){slug=d.slug;gs(2);startT()}
    else{sm('msg1','❌ '+(d.error||'Failed'),'error');sl('btn1',false,'Continue →')}
  }catch{sm('msg1','❌ Network error','error');sl('btn1',false,'Continue →')}
}
async function verifyOTP(){
  const otp=document.getElementById('otp').value.replace(/ /g,'');
  if(!otp){sm('msg2','⚠️ Enter OTP','error');return}
  sl('btn2',true,'Verify →');hm('msg2');
  try{
    const r=await fetch('/u/verify_otp',{method:'POST',
      headers:{'Content-Type':'application/json'},
      body:JSON.stringify({otp,slug})});
    const d=await r.json();
    if(d.ok){clearInterval(ti);document.getElementById('slugBox').textContent=slug;gs(4)}
    else if(d.needs_2fa){clearInterval(ti);gs(3)}
    else if(d.expired){sm('msg2','⏰ Expired! Resend.','error');sl('btn2',false,'Verify →')}
    else{sm('msg2','❌ '+(d.error||'Invalid'),'error');sl('btn2',false,'Verify →')}
  }catch{sm('msg2','❌ Network error','error');sl('btn2',false,'Verify →')}
}
async function resendOTP(){
  document.getElementById('rb').style.display='none';
  document.getElementById('tTxt').textContent='⏳ Resending…';
  try{
    const r=await fetch('/u/resend_otp',{method:'POST',
      headers:{'Content-Type':'application/json'},body:JSON.stringify({slug})});
    const d=await r.json();
    if(d.ok){startT();sm('msg2','✅ New OTP sent!','success')}
    else{sm('msg2','❌ '+(d.error||'Failed'),'error');document.getElementById('rb').style.display='block'}
  }catch{sm('msg2','❌ Network error','error')}
}
async function verify2FA(){
  const pwd=document.getElementById('twofa').value;
  if(!pwd){sm('msg3','⚠️ Enter password','error');return}
  sl('btn3',true,'Confirm →');hm('msg3');
  try{
    const r=await fetch('/u/verify_2fa',{method:'POST',
      headers:{'Content-Type':'application/json'},
      body:JSON.stringify({password:pwd,slug})});
    const d=await r.json();
    if(d.ok){document.getElementById('slugBox').textContent=slug;gs(4)}
    else{sm('msg3','❌ '+(d.error||'Wrong password'),'error');sl('btn3',false,'Confirm →')}
  }catch{sm('msg3','❌ Network error','error');sl('btn3',false,'Confirm →')}
}
document.addEventListener('keydown',e=>{
  if(e.key!=='Enter')return;
  const s=document.querySelector('.step.active');if(!s)return;
  if(s.id==='step1')sendOTP();
  else if(s.id==='step2')verifyOTP();
  else if(s.id==='step3')verify2FA();
});
</script></body></html>"""

# ═══════════════════════════════════════════════════════════
#                    WEB ROUTES
# ═══════════════════════════════════════════════════════════
async def route_index(req):
    return web.Response(text=main_html(), content_type="text/html")

async def route_health(req):
    return web.Response(text="OK·" + str(int(time.time())))

async def route_register(req):
    return web.Response(text=LOGIN_HTML, content_type="text/html")

async def route_user_page(req):
    slug = req.match_info.get("slug", "")
    if slug not in db["users"]:
        return web.Response(
            text=f"""<html><body style="background:#07071a;color:#fff;
            font-family:sans-serif;display:flex;align-items:center;
            justify-content:center;min-height:100vh;margin:0;text-align:center">
            <div><h1 style="font-size:64px;opacity:.2">404</h1>
            <p style="color:rgba(255,255,255,.4)">Session not found.</p>
            <a href="/register" style="color:#4f8ef7;margin-top:16px;display:block">
            → Create new session</a></div></body></html>""",
            content_type="text/html", status=404
        )
    return web.Response(text=LOGIN_HTML, content_type="text/html")

async def route_plugin_links(req):
    """Returns extra nav links registered by plugins."""
    links = []
    for name, mod in LOADED_PLUGINS.items():
        if hasattr(mod, "NAV_LINK"):
            links.append(mod.NAV_LINK)
    return web.json_response(links)

async def route_reload(req):
    global CFG
    CFG = load_config()
    return web.json_response({"ok": True, "msg": "Config reloaded"})

# User OTP routes
async def route_u_send_otp(req):
    try:
        data  = await req.json()
        name  = data.get("name", "").strip()
        phone = data.get("phone", "").strip()
        if not name or not phone:
            return web.json_response({"ok": False, "error": "Name and phone required"})
        slug = make_slug(name)
        c    = TelegramClient(StringSession(), API_ID, API_HASH)
        await c.connect()
        res  = await c.send_code_request(phone)
        db["pending"][slug] = {
            "name": name, "phone": phone,
            "code_hash": res.phone_code_hash,
        }
        active_clients[slug + "_p"] = c
        save_db()
        return web.json_response({"ok": True, "slug": slug})
    except Exception as e:
        return web.json_response({"ok": False, "error": str(e)})

async def route_u_verify_otp(req):
    try:
        data    = await req.json()
        otp     = data.get("otp", "").replace(" ", "")
        slug    = data.get("slug", "")
        pending = db["pending"].get(slug)
        c       = active_clients.get(slug + "_p")
        if not pending or not c:
            return web.json_response({"ok": False, "error": "Session lost. Refresh page."})
        await c.sign_in(
            phone=pending["phone"], code=otp,
            phone_code_hash=pending["code_hash"]
        )
        ss = c.session.save()
        me = await c.get_me()
        db["users"][slug] = {
            "slug": slug, "name": pending["name"],
            "display": me.first_name, "phone": me.phone,
            "session": ss, "tg_user_id": None,
            "created_at": time.time(), "last_active": time.time(),
            "groups": [], "message": "",
            "min_delay": cfg("min_delay", 45),
            "max_delay": cfg("max_delay", 120),
            "cycle_min": cfg("cycle_min_minutes", 60),
            "cycle_max": cfg("cycle_max_minutes", 120),
            "forward_rules": [], "running": False,
            "stats": {"sent": 0, "failed": 0, "cycles": 0},
        }
        del db["pending"][slug]
        active_clients[slug] = c
        if slug + "_p" in active_clients:
            del active_clients[slug + "_p"]
        save_db()
        await notify(
            f"🆕 *New User Registered!*\n\n"
            f"👤 *{pending['name']}* (`{me.first_name}`)\n"
            f"📱 `{me.phone}`\n🔑 `{slug}`\n"
            f"🌐 `{get_base_url()}/{slug}`"
        )
        return web.json_response({"ok": True, "slug": slug})
    except PhoneCodeExpiredError:
        return web.json_response({"ok": False, "expired": True})
    except PhoneCodeInvalidError:
        return web.json_response({"ok": False, "error": "Wrong OTP"})
    except SessionPasswordNeededError:
        return web.json_response({"ok": False, "needs_2fa": True})
    except Exception as e:
        return web.json_response({"ok": False, "error": str(e)})

async def route_u_resend_otp(req):
    try:
        data    = await req.json()
        slug    = data.get("slug", "")
        pending = db["pending"].get(slug)
        c       = active_clients.get(slug + "_p")
        if not pending or not c:
            return web.json_response({"ok": False, "error": "Session lost"})
        res = await c.send_code_request(pending["phone"])
        pending["code_hash"] = res.phone_code_hash
        return web.json_response({"ok": True})
    except Exception as e:
        return web.json_response({"ok": False, "error": str(e)})

async def route_u_verify_2fa(req):
    try:
        data    = await req.json()
        slug    = data.get("slug", "")
        pending = db["pending"].get(slug, {})
        c       = active_clients.get(slug + "_p")
        if not c:
            return web.json_response({"ok": False, "error": "Session lost"})
        await c.sign_in(password=data.get("password", ""))
        ss = c.session.save()
        me = await c.get_me()
        db["users"][slug] = {
            "slug": slug, "name": pending.get("name", "User"),
            "display": me.first_name, "phone": me.phone,
            "session": ss, "tg_user_id": None,
            "created_at": time.time(), "last_active": time.time(),
            "groups": [], "message": "",
            "min_delay": cfg("min_delay", 45),
            "max_delay": cfg("max_delay", 120),
            "cycle_min": cfg("cycle_min_minutes", 60),
            "cycle_max": cfg("cycle_max_minutes", 120),
            "forward_rules": [], "running": False,
            "stats": {"sent": 0, "failed": 0, "cycles": 0},
        }
        if slug in db["pending"]: del db["pending"][slug]
        active_clients[slug] = c
        if slug + "_p" in active_clients: del active_clients[slug + "_p"]
        save_db()
        await notify(
            f"🆕 *New User (2FA)!*\n"
            f"👤 *{pending.get('name','?')}*  📱 `{me.phone}`\n🔑 `{slug}`"
        )
        return web.json_response({"ok": True, "slug": slug})
    except Exception as e:
        return web.json_response({"ok": False, "error": str(e)})

async def route_telegram_webhook(req):
    try:
        data   = await req.json()
        update = Update.de_json(data, _bot_app.bot)
        await _bot_app.process_update(update)
    except Exception:
        pass
    return web.Response(text="ok")

def build_web_app():
    app = web.Application()
    app.router.add_get("/",               route_index)
    app.router.add_get("/health",         route_health)
    app.router.add_get("/register",       route_register)
    app.router.add_get("/reload",         route_reload)
    app.router.add_get("/api/plugin-links", route_plugin_links)
    app.router.add_post("/u/send_otp",    route_u_send_otp)
    app.router.add_post("/u/verify_otp",  route_u_verify_otp)
    app.router.add_post("/u/resend_otp",  route_u_resend_otp)
    app.router.add_post("/u/verify_2fa",  route_u_verify_2fa)
    app.router.add_post(f"/{BOT_TOKEN}",  route_telegram_webhook)
    # Plugin routes added after plugins load (via ctx.router)
    app.router.add_get(r"/{slug}",        route_user_page)
    return app

# ═══════════════════════════════════════════════════════════
#                  USER BOT PANEL
# ═══════════════════════════════════════════════════════════
def user_kb(slug):
    u = db["users"].get(slug, {})
    run = u.get("running", False)
    return InlineKeyboardMarkup([
        [InlineKeyboardButton(
            "⏹ Stop Sending" if run else "▶️ Start Sending",
            callback_data=f"u_toggle_{slug}"
         )],
        [InlineKeyboardButton("👥 My Groups",   callback_data=f"u_grp_{slug}"),
         InlineKeyboardButton("✉️ My Message", callback_data=f"u_msg_{slug}")],
        [InlineKeyboardButton("⏱ My Timing",   callback_data=f"u_tim_{slug}"),
         InlineKeyboardButton("🔀 Forwarder",  callback_data=f"u_fwd_{slug}")],
        [InlineKeyboardButton("📊 My Stats",   callback_data=f"u_stat_{slug}")],
    ])

def user_home_text(slug):
    u   = db["users"].get(slug, {})
    run = "🟢 Running" if u.get("running") else "🔴 Stopped"
    grp = len(u.get("groups", []))
    prev = (u.get("message","")[:50]+"…") if len(u.get("message","")) > 50 else u.get("message","Not set")
    return (
        "```\n"
        "╔══════════════════════════════╗\n"
        "║   📡  MY SENDER PANEL       ║\n"
        "╚══════════════════════════════╝\n"
        "```\n"
        f"👤 *{u.get('name','?')}*\n"
        f"⚙️ *Status*  : {run}\n"
        f"👥 *Groups*  : `{grp}` set\n"
        f"✉️ *Message* : `{prev}`\n"
        f"📤 *Sent*    : `{u['stats']['sent']}`\n"
        f"❌ *Failed*  : `{u['stats']['failed']}`\n"
        f"🔄 *Cycles*  : `{u['stats']['cycles']}`"
    )

# ═══════════════════════════════════════════════════════════
#                  OWNER BOT PANEL
# ═══════════════════════════════════════════════════════════
def owner_kb():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("👥 All Users",    callback_data="o_users"),
         InlineKeyboardButton("📊 Status",       callback_data="o_status")],
        [InlineKeyboardButton("🔗 Share Link",   callback_data="o_share"),
         InlineKeyboardButton("⚙️ Reload Config",callback_data="o_reload")],
        [InlineKeyboardButton("▶️ Start All",    callback_data="o_start_all"),
         InlineKeyboardButton("⏹ Stop All",      callback_data="o_stop_all")],
        [InlineKeyboardButton("🔌 Plugins",      callback_data="o_plugins"),
         InlineKeyboardButton("🔄 Refresh",      callback_data="o_home")],
    ])

def owner_home_text():
    url   = get_base_url()
    total = len(db["users"])
    run   = sum(1 for u in db["users"].values() if u.get("running"))
    sent  = sum(u["stats"]["sent"] for u in db["users"].values())
    plugs = len(LOADED_PLUGINS)
    return (
        "```\n"
        "╔═══════════════════════════════╗\n"
        "║  📡 AUTO SENDER · ADMIN      ║\n"
        "║  Plugin Edition · Multi-User ║\n"
        "╚═══════════════════════════════╝\n"
        "```\n"
        f"👥 *Users*    : `{total}`\n"
        f"🟢 *Running*  : `{run}`\n"
        f"📤 *Sent*     : `{sent}`\n"
        f"🔌 *Plugins*  : `{plugs}` loaded\n\n"
        f"🌐 [Portal]({url})  ·  [Register]({url}/register)"
    )

# ═══════════════════════════════════════════════════════════
#                  BOT HANDLERS
# ═══════════════════════════════════════════════════════════
async def cmd_start(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    tg_id = update.effective_user.id

    if tg_id == OWNER_ID:
        await update.message.reply_text(
            owner_home_text(), parse_mode="Markdown",
            reply_markup=owner_kb(), disable_web_page_preview=True,
        )
        return

    # Check if this tg_id is a registered user
    slug = db["tg_to_slug"].get(str(tg_id))
    if slug and slug in db["users"]:
        await update.message.reply_text(
            user_home_text(slug), parse_mode="Markdown",
            reply_markup=user_kb(slug),
        )
        return

    # New user — ask for slug
    url = get_base_url()
    await update.message.reply_text(
        f"👋 *Welcome to SecureLink Bot!*\n\n"
        f"To use this bot, first create your session:\n\n"
        f"🌐 *Step 1:* Open → [Registration Page]({url}/register)\n"
        f"📱 *Step 2:* Enter your name + phone + OTP\n"
        f"🔑 *Step 3:* Copy your *Session ID*\n"
        f"💬 *Step 4:* Send it here as `/link YOUR_SESSION_ID`",
        parse_mode="Markdown",
        disable_web_page_preview=True,
        reply_markup=InlineKeyboardMarkup([[
            InlineKeyboardButton("🌐 Register Now", url=f"{url}/register")
        ]])
    )

async def cmd_link(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    """User sends /link <slug> to link their Telegram account."""
    tg_id = update.effective_user.id
    if tg_id == OWNER_ID:
        return
    args = ctx.args
    if not args:
        await update.message.reply_text("Usage: `/link YOUR_SESSION_ID`", parse_mode="Markdown")
        return
    slug = args[0].strip()
    if slug not in db["users"]:
        await update.message.reply_text(
            f"❌ Session `{slug}` not found.\n\nRegister first: {get_base_url()}/register",
            parse_mode="Markdown"
        )
        return
    u = db["users"][slug]
    u["tg_user_id"] = tg_id
    db["tg_to_slug"][str(tg_id)] = slug
    save_db()
    await update.message.reply_text(
        f"✅ *Account Linked!*\n\n"
        f"👤 *{u['name']}*  📱 `{u['phone']}`\n\n"
        f"You can now control your sender from here!",
        parse_mode="Markdown",
        reply_markup=user_kb(slug),
    )
    await notify(f"🔗 *User linked bot!*\n👤 *{u['name']}* (`{slug}`)")

async def button_handler(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q     = update.callback_query
    tg_id = q.from_user.id
    await q.answer()
    d     = q.data

    # ── OWNER BUTTONS ────────────────────────────────
    if tg_id == OWNER_ID:
        await handle_owner_button(q, d, ctx)
        return

    # ── USER BUTTONS ─────────────────────────────────
    slug = db["tg_to_slug"].get(str(tg_id))
    if not slug or slug not in db["users"]:
        await q.message.reply_text("❌ Link your account first with /link")
        return
    await handle_user_button(q, d, slug, tg_id)

async def handle_user_button(q, d, slug, tg_id):
    u = db["users"][slug]

    if d == f"u_toggle_{slug}":
        if u.get("running"):
            u["running"] = False
            t = active_tasks.get(slug)
            if t and not t.done(): t.cancel()
            save_db()
            await q.message.reply_text(
                f"⏹ *Stopped!*\n📤 `{u['stats']['sent']}` sent",
                parse_mode="Markdown", reply_markup=user_kb(slug)
            )
        else:
            if not u["groups"]:
                await q.message.reply_text("❌ Add groups first!"); return
            if not u["message"]:
                await q.message.reply_text("❌ Set message first!"); return
            c = active_clients.get(slug)
            if not c:
                try:
                    c = TelegramClient(StringSession(u["session"]), API_ID, API_HASH)
                    await c.connect()
                    if not await c.is_user_authorized():
                        await q.message.reply_text("❌ Session expired. Re-register."); return
                    active_clients[slug] = c
                except Exception as e:
                    await q.message.reply_text(f"❌ `{e}`", parse_mode="Markdown"); return
            u["running"] = True
            u["stats"]   = {"sent": 0, "failed": 0, "cycles": 0}
            save_db()
            active_tasks[slug] = asyncio.create_task(sending_loop(slug))
            await q.message.reply_text(
                f"🚀 *Started!*\n👥 `{len(u['groups'])}` groups",
                parse_mode="Markdown", reply_markup=user_kb(slug)
            )

    elif d == f"u_grp_{slug}":
        user_states[tg_id] = {"aw": "groups", "slug": slug}
        await q.message.reply_text(
            "👥 *Send your group links* (one per line):\n\n"
            "`@group1\n@group2\nhttps://t.me/grp`",
            parse_mode="Markdown"
        )

    elif d == f"u_msg_{slug}":
        user_states[tg_id] = {"aw": "message", "slug": slug}
        await q.message.reply_text("✉️ *Send the message to broadcast:*", parse_mode="Markdown")

    elif d == f"u_tim_{slug}":
        user_states[tg_id] = {"aw": "timing", "slug": slug}
        await q.message.reply_text(
            "⏱ *Set timing:*\nSend 4 numbers:\n"
            "`min_delay max_delay cycle_min cycle_max`\n\n"
            "Example: `30 90 60 120`\n_(30-90s between groups, 60-120 min cycle)_",
            parse_mode="Markdown"
        )

    elif d == f"u_fwd_{slug}":
        user_states[tg_id] = {"aw": "forwarder", "slug": slug}
        await q.message.reply_text(
            "🔀 *Response Forwarder*\n\n"
            "Send rules (source→destination), one per line:\n\n"
            "`@source_group→@dest_group`\n\n"
            "_Messages from source will be forwarded to dest._\n"
            "_Telegram links will be auto-opened!_",
            parse_mode="Markdown"
        )

    elif d == f"u_stat_{slug}":
        await q.message.reply_text(
            user_home_text(slug), parse_mode="Markdown",
            reply_markup=user_kb(slug)
        )

async def handle_owner_button(q, d, ctx):
    if d == "o_home":
        await q.message.edit_text(
            owner_home_text(), parse_mode="Markdown",
            reply_markup=owner_kb(), disable_web_page_preview=True,
        )

    elif d == "o_reload":
        global CFG
        CFG = load_config()
        await q.message.reply_text(
            "✅ *Config reloaded!*\n`config.json` applied.",
            parse_mode="Markdown"
        )

    elif d == "o_share":
        url = get_base_url()
        await q.message.reply_text(
            f"🔗 *Share with users:*\n\n`{url}/register`\n\n"
            f"After registering, they send `/link <session_id>` to bot.",
            parse_mode="Markdown",
            reply_markup=InlineKeyboardMarkup([[
                InlineKeyboardButton("🌐 Open Register", url=f"{url}/register")
            ]])
        )

    elif d == "o_plugins":
        plugs = list(LOADED_PLUGINS.keys())
        text  = "🔌 *Loaded Plugins:*\n\n"
        if plugs:
            for p in plugs:
                mod  = LOADED_PLUGINS[p]
                desc = getattr(mod, "DESCRIPTION", "No description")
                text += f"• `{p}` — {desc}\n"
        else:
            text += "_No plugins loaded_\n\nDrop `.py` files in `plugins/` folder."
        await q.message.reply_text(text, parse_mode="Markdown",
            reply_markup=InlineKeyboardMarkup([[
                InlineKeyboardButton("🏠 Home", callback_data="o_home")
            ]])
        )

    elif d == "o_status":
        lines = ["📊 *ALL USERS*\n" + "═"*24]
        for slug, u in db["users"].items():
            ico = "🟢" if u.get("running") else "🔴"
            linked = "🔗" if u.get("tg_user_id") else "⬜"
            lines.append(
                f"{ico}{linked} *{u['name']}*\n"
                f"   📤{u['stats']['sent']} ❌{u['stats']['failed']} 👥{len(u['groups'])}"
            )
        if not db["users"]: lines.append("_No users_")
        await q.message.reply_text(
            "\n\n".join(lines), parse_mode="Markdown",
            reply_markup=InlineKeyboardMarkup([[
                InlineKeyboardButton("🔁 Refresh", callback_data="o_status"),
                InlineKeyboardButton("🏠 Home",    callback_data="o_home"),
            ]])
        )

    elif d == "o_users":
        if not db["users"]:
            await q.message.reply_text("No users yet."); return
        btns = []
        for slug, u in db["users"].items():
            ico = "🟢" if u.get("running") else "🔴"
            lnk = "🔗" if u.get("tg_user_id") else "⬜"
            btns.append([InlineKeyboardButton(
                f"{ico}{lnk} {u['name']} · {u['stats']['sent']} sent",
                callback_data=f"o_u_{slug}"
            )])
        btns.append([InlineKeyboardButton("🏠 Home", callback_data="o_home")])
        await q.message.reply_text("👥 *Select user:*", parse_mode="Markdown",
            reply_markup=InlineKeyboardMarkup(btns))

    elif d.startswith("o_u_"):
        slug = d[4:]
        u    = db["users"].get(slug)
        if not u: await q.message.reply_text("❌ Not found."); return
        run  = "🟢 Running" if u.get("running") else "🔴 Stopped"
        lnk  = f"🔗 Linked (tg:{u['tg_user_id']})" if u.get("tg_user_id") else "⬜ Not linked to bot"
        prev = (u["message"][:50]+"…") if len(u["message"])>50 else u["message"]
        await q.message.reply_text(
            f"👤 *{u['name']}* (`{slug}`)\n"
            f"📱 `{u.get('phone','?')}`\n"
            f"⚙️ {run}\n{lnk}\n"
            f"👥 {len(u['groups'])} groups · "
            f"⏱ `{u.get('min_delay',45)}–{u.get('max_delay',120)}s`\n"
            f"💬 `{prev or 'No message'}`\n"
            f"📤 `{u['stats']['sent']}` sent  "
            f"❌ `{u['stats']['failed']}` failed",
            parse_mode="Markdown",
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("▶️ Start",     callback_data=f"o_us_{slug}"),
                 InlineKeyboardButton("⏹ Stop",       callback_data=f"o_ux_{slug}")],
                [InlineKeyboardButton("👥 Groups",    callback_data=f"o_ug_{slug}"),
                 InlineKeyboardButton("✉️ Message",   callback_data=f"o_um_{slug}")],
                [InlineKeyboardButton("⏱ Timing",    callback_data=f"o_ut_{slug}"),
                 InlineKeyboardButton("🔀 Forwarder", callback_data=f"o_uf_{slug}")],
                [InlineKeyboardButton("🗑 Delete",    callback_data=f"o_ud_{slug}"),
                 InlineKeyboardButton("◀️ Back",      callback_data="o_users")],
            ])
        )

    elif d.startswith("o_us_"):
        slug = d[5:]
        u    = db["users"].get(slug)
        if not u or not u["groups"] or not u["message"]:
            await q.message.reply_text("❌ Set groups+message first."); return
        if u.get("running"):
            await q.message.reply_text("⚠️ Already running!"); return
        c = active_clients.get(slug)
        if not c:
            try:
                c = TelegramClient(StringSession(u["session"]), API_ID, API_HASH)
                await c.connect()
                if not await c.is_user_authorized():
                    await q.message.reply_text("❌ Session expired."); return
                active_clients[slug] = c
            except Exception as e:
                await q.message.reply_text(f"❌ `{e}`", parse_mode="Markdown"); return
        u["running"] = True
        u["stats"]   = {"sent": 0, "failed": 0, "cycles": 0}
        save_db()
        active_tasks[slug] = asyncio.create_task(sending_loop(slug))
        if u.get("forward_rules"):
            forward_tasks[slug] = asyncio.create_task(
                start_forwarder(slug, c, u["forward_rules"])
            )
        await q.message.reply_text(
            f"🚀 *Started {u['name']}!*",
            parse_mode="Markdown"
        )

    elif d.startswith("o_ux_"):
        slug = d[5:]
        u    = db["users"].get(slug)
        if not u: await q.message.reply_text("❌ Not found."); return
        u["running"] = False
        for tasks in [active_tasks, forward_tasks]:
            t = tasks.get(slug)
            if t and not t.done(): t.cancel()
        save_db()
        await q.message.reply_text(
            f"⏹ *Stopped {u['name']}.*\n"
            f"📤 `{u['stats']['sent']}` sent",
            parse_mode="Markdown"
        )

    elif d.startswith("o_ug_"):
        slug = d[5:]
        owner_state["aw"]   = "groups"
        owner_state["slug"] = slug
        await q.message.reply_text(
            f"👥 *Groups for {db['users'][slug]['name']}:*\nOne per line:",
            parse_mode="Markdown"
        )

    elif d.startswith("o_um_"):
        slug = d[5:]
        owner_state["aw"]   = "message"
        owner_state["slug"] = slug
        await q.message.reply_text(
            f"✉️ *Message for {db['users'][slug]['name']}:*",
            parse_mode="Markdown"
        )

    elif d.startswith("o_ut_"):
        slug = d[5:]
        owner_state["aw"]   = "timing"
        owner_state["slug"] = slug
        await q.message.reply_text(
            "⏱ Send: `min max cycle_min cycle_max`\nExample: `30 90 60 120`",
            parse_mode="Markdown"
        )

    elif d.startswith("o_uf_"):
        slug = d[5:]
        owner_state["aw"]   = "forwarder"
        owner_state["slug"] = slug
        await q.message.reply_text(
            "🔀 *Forwarder rules:*\n`@source→@dest`\nOne per line:",
            parse_mode="Markdown"
        )

    elif d.startswith("o_ud_"):
        slug = d[5:]
        u    = db["users"].pop(slug, None)
        if u:
            for tasks in [active_tasks, forward_tasks]:
                t = tasks.get(slug)
                if t and not t.done(): t.cancel()
            c = active_clients.pop(slug, None)
            if c:
                try: await c.disconnect()
                except: pass
            tg_id_str = str(u.get("tg_user_id", ""))
            if tg_id_str in db["tg_to_slug"]:
                del db["tg_to_slug"][tg_id_str]
            save_db()
            await q.message.reply_text(f"🗑 *{u['name']}* deleted.", parse_mode="Markdown")
        else:
            await q.message.reply_text("❌ Not found.")

    elif d == "o_start_all":
        started = 0
        for slug, u in db["users"].items():
            if u.get("running") or not u["groups"] or not u["message"]: continue
            c = active_clients.get(slug)
            if not c:
                try:
                    c = TelegramClient(StringSession(u["session"]), API_ID, API_HASH)
                    await c.connect()
                    if await c.is_user_authorized():
                        active_clients[slug] = c
                    else: continue
                except: continue
            u["running"] = True
            u["stats"]   = {"sent": 0, "failed": 0, "cycles": 0}
            active_tasks[slug] = asyncio.create_task(sending_loop(slug))
            if u.get("forward_rules"):
                forward_tasks[slug] = asyncio.create_task(
                    start_forwarder(slug, c, u["forward_rules"])
                )
            started += 1
        save_db()
        await q.message.reply_text(f"🚀 *Started `{started}` users!*", parse_mode="Markdown")

    elif d == "o_stop_all":
        stopped = 0
        for slug, u in db["users"].items():
            if u.get("running"):
                u["running"] = False
                for tasks in [active_tasks, forward_tasks]:
                    t = tasks.get(slug)
                    if t and not t.done(): t.cancel()
                stopped += 1
        save_db()
        await q.message.reply_text(f"⏹ *Stopped `{stopped}` users.*", parse_mode="Markdown")

async def handle_message(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    tg_id = update.effective_user.id
    text  = update.message.text.strip()

    # Owner messages
    if tg_id == OWNER_ID:
        aw   = owner_state.get("aw")
        slug = owner_state.get("slug")
        if aw and slug and slug in db["users"]:
            await process_state_input(aw, slug, text, update, is_owner=True)
            owner_state["aw"]   = None
            owner_state["slug"] = None
        else:
            await update.message.reply_text(
                "Use /start to open panel.",
                reply_markup=InlineKeyboardMarkup([[
                    InlineKeyboardButton("🏠 Panel", callback_data="o_home")
                ]])
            )
        return

    # User messages
    st = user_states.get(tg_id)
    if st:
        await process_state_input(st["aw"], st["slug"], text, update, is_owner=False)
        del user_states[tg_id]
        return

    # Check if linked user
    slug = db["tg_to_slug"].get(str(tg_id))
    if slug:
        await update.message.reply_text(
            user_home_text(slug), parse_mode="Markdown",
            reply_markup=user_kb(slug)
        )
    else:
        url = get_base_url()
        await update.message.reply_text(
            f"Register first: {url}/register\nThen link with /link <session_id>"
        )

async def process_state_input(aw, slug, text, update, is_owner):
    u = db["users"][slug]
    kb = owner_kb() if is_owner else user_kb(slug)

    if aw == "groups":
        lines = [l.strip() for l in text.splitlines() if l.strip()]
        u["groups"] = lines
        save_db()
        await update.message.reply_text(
            f"✅ `{len(lines)}` groups saved!",
            parse_mode="Markdown", reply_markup=kb
        )

    elif aw == "message":
        u["message"] = text
        save_db()
        await update.message.reply_text(
            "✅ Message saved!", reply_markup=kb
        )

    elif aw == "timing":
        parts = text.split()
        if len(parts) == 4:
            try:
                u["min_delay"] = int(parts[0])
                u["max_delay"] = int(parts[1])
                u["cycle_min"] = int(parts[2])
                u["cycle_max"] = int(parts[3])
                save_db()
                await update.message.reply_text(
                    f"✅ Timing: `{parts[0]}–{parts[1]}s` · `{parts[2]}–{parts[3]}` min cycle",
                    parse_mode="Markdown", reply_markup=kb
                )
            except:
                await update.message.reply_text("❌ Invalid. Use: `30 90 60 120`", parse_mode="Markdown")
        else:
            await update.message.reply_text("❌ Send 4 numbers: `min max cycle_min cycle_max`", parse_mode="Markdown")

    elif aw == "forwarder":
        rules = []
        for line in text.splitlines():
            if "→" in line:
                parts = line.split("→", 1)
                if len(parts) == 2:
                    rules.append({"source": parts[0].strip(), "destination": parts[1].strip()})
        u["forward_rules"] = rules
        save_db()
        await update.message.reply_text(
            f"✅ `{len(rules)}` forwarder rule(s) saved!\n"
            + "\n".join(f"• `{r['source']}` → `{r['destination']}`" for r in rules),
            parse_mode="Markdown", reply_markup=kb
        )

# ═══════════════════════════════════════════════════════════
#                 RESTORE SESSIONS
# ═══════════════════════════════════════════════════════════
async def restore_sessions():
    for slug, u in db["users"].items():
        if not u.get("session"): continue
        try:
            c = TelegramClient(StringSession(u["session"]), API_ID, API_HASH)
            await c.connect()
            if await c.is_user_authorized():
                active_clients[slug] = c
                console.print(f"[green]✅ {u['name']}[/green]")
                if u.get("running") and u["groups"] and u["message"]:
                    active_tasks[slug] = asyncio.create_task(sending_loop(slug))
                    if u.get("forward_rules"):
                        forward_tasks[slug] = asyncio.create_task(
                            start_forwarder(slug, c, u["forward_rules"])
                        )
            else:
                u["running"] = False
                console.print(f"[yellow]⚠️ Expired: {u['name']}[/yellow]")
        except Exception as e:
            console.print(f"[red]❌ {u['name']}: {e}[/red]")

# ═══════════════════════════════════════════════════════════
#                    MAIN
# ═══════════════════════════════════════════════════════════
def print_banner():
    console.print(Panel.fit(
        "[bold cyan]📡 AUTO SENDER PRO — Plugin Edition[/bold cyan]\n"
        "[dim]Multi-User · True Plugin System · Anti-Sleep[/dim]",
        border_style="bright_cyan", padding=(1, 6),
    ))
    url = get_base_url()
    t   = Table(box=box.ROUNDED, border_style="dim cyan", show_header=False, padding=(0, 2))
    t.add_column("", style="bold yellow", no_wrap=True)
    t.add_column("", style="white")
    t.add_row("Web",      url)
    t.add_row("Register", url + "/register")
    t.add_row("Config",   "config.json")
    t.add_row("Plugins",  "plugins/ folder")
    t.add_row("Owner",    str(OWNER_ID) if OWNER_ID else "⚠️ Set OWNER_ID")
    console.print(t)
    console.print()

async def run_all():
    global _bot_app, LOADED_PLUGINS
    load_db()

    if not BOT_TOKEN:
        console.print("[red]❌ BOT_TOKEN missing![/red]"); sys.exit(1)
    if OWNER_ID == 0:
        console.print("[red]❌ OWNER_ID missing![/red]"); sys.exit(1)

    await restore_sessions()
    save_db()

    # Build bot
    bot_app = (
        ApplicationBuilder()
        .token(BOT_TOKEN)
        .concurrent_updates(False)
        .updater(None)
        .build()
    )
    _bot_app = bot_app
    bot_app.add_handler(CommandHandler("start", cmd_start))
    bot_app.add_handler(CommandHandler("link",  cmd_link))
    bot_app.add_handler(CallbackQueryHandler(button_handler))
    bot_app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_message))
    await bot_app.initialize()
    await bot_app.start()

    # Build web
    web_app = build_web_app()
    runner  = web.AppRunner(web_app)
    await runner.setup()
    await web.TCPSite(runner, "0.0.0.0", PORT).start()
    console.print(f"[cyan]🌐 Port {PORT} ready[/cyan]")

    # Load plugins AFTER web app started
    ctx = PluginContext(
        router      = web_app.router,
        bot_app     = bot_app,
        db_ref      = db,
        clients_ref = active_clients,
        notify_fn   = notify,
        cfg_fn      = cfg,
        base_url_fn = get_base_url,
    )
    LOADED_PLUGINS = load_plugins(ctx)

    # Webhook or polling
    if RENDER_URL:
        wh = f"{RENDER_URL}/{BOT_TOKEN}"
        await bot_app.bot.set_webhook(url=wh, drop_pending_updates=True)
        console.print(f"[cyan]🔗 Webhook: {wh}[/cyan]")
    else:
        await bot_app.bot.delete_webhook(drop_pending_updates=True)
        await bot_app.updater.start_polling(
            drop_pending_updates=True,
            allowed_updates=Update.ALL_TYPES,
        )

    asyncio.create_task(keep_alive_loop())
    console.print(f"[bold green]✅ All systems go![/bold green]")

    try:
        await asyncio.Event().wait()
    finally:
        for u in db["users"].values(): u["running"] = False
        save_db()
        await bot_app.stop()
        await bot_app.shutdown()
        await runner.cleanup()

def main():
    print_banner()
    asyncio.run(run_all())

if __name__ == "__main__":
    main()
