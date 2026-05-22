# 📡 AUTO SENDER PRO — Plugin Edition

## 🗂️ File Structure
```
main.py              ← Core engine (NEVER edit)
config.json          ← Settings (edit freely)
requirements.txt     ← Dependencies
render.yaml          ← Render config
plugins/
  example_page.py    ← Example: adds /tools page
  stats_api.py       ← Example: adds /api/stats
  HOW_TO_ADD_PLUGIN.md ← Guide to add your own
```

## 🚀 Render Deploy
1. Upload all files to GitHub
2. Render → New Web Service → Connect repo
3. Env vars:
   - `OWNER_ID` = your Telegram user ID
   - `BOT_TOKEN` = your bot token
   - `PYTHON_VERSION` = 3.12.0

## 👥 User Flow
1. Owner shares: `https://yourapp.onrender.com/register`
2. User opens → enters name + phone → OTP → gets Session ID
3. User opens Telegram bot → sends `/link SESSION_ID`
4. User now has their OWN panel in the bot!

## 🔌 Add New Features (Plugin)
1. Create `plugins/myfeature.py`
2. Add `setup(ctx)` function
3. Register routes/handlers inside `setup()`
4. Push to GitHub → redeploy!

## ⚙️ Update Settings (No Redeploy)
Edit `config.json` → push to GitHub → bot: ⚙️ Reload Config

## 🔀 Response Forwarder
User panel → 🔀 Forwarder → send:
`@source_group→@destination_group`
Messages auto-forwarded + Telegram links auto-opened!
