import asyncio, os, json, hmac
from flask import Flask, request
from telegram import Update
from bot import build_app, db, init_db, check_payments
app = Flask(__name__)

async def handle(payload=None):
    init_db()
    async with build_app() as bot:
        if payload is None:
            await check_payments(type('Ctx', (), {'bot':bot.bot})())
            return
        update = Update.de_json(payload, bot.bot)
        user = update.effective_user
        if user:
            with db() as c:
                r=c.execute('SELECT data FROM sessions WHERE id=?',(user.id,)).fetchone()
            if r: bot.user_data[user.id].update(json.loads(r['data']))
        await bot.process_update(update)
        if user:
            with db() as c:
                c.execute('INSERT INTO sessions(id,data) VALUES(?,?) ON CONFLICT(id) DO UPDATE SET data=EXCLUDED.data',(user.id,json.dumps(bot.user_data[user.id])))

@app.get('/')
def home(): return 'MestreXit Bot online'

@app.post('/webhook')
def webhook():
    if not hmac.compare_digest(request.headers.get('X-Telegram-Bot-Api-Secret-Token',''),os.environ['WEBHOOK_SECRET']): return 'Forbidden',403
    asyncio.run(handle(request.get_json()))
    return 'OK'

@app.post('/payment')
def payment():
    # Never trust payment status from the callback; query the provider directly.
    asyncio.run(handle())
    return 'OK'

@app.get('/check')
def check():
    if not hmac.compare_digest(request.headers.get('Authorization',''),'Bearer '+os.environ['CRON_SECRET']): return 'Forbidden',403
    asyncio.run(handle())
    return 'OK'
