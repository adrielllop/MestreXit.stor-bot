import asyncio
import logging
import os
import psycopg
from psycopg.rows import dict_row
import json
import uuid
from datetime import datetime, timezone
from typing import Optional

import httpx
from dotenv import load_dotenv
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.constants import ParseMode
from telegram.ext import Application, CallbackQueryHandler, CommandHandler, ContextTypes, MessageHandler, filters

load_dotenv()
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger(__name__)
BOT_TOKEN = os.environ["BOT_TOKEN"].strip()
ADMIN_ID = int(os.getenv("ADMIN_TELEGRAM_ID", "8646015281"))
DB_PATH = os.getenv("DB_PATH", "bot.sqlite3")
MP_BASE = "https://api.mercadopago.com"
MISTIC_BASE = "https://api.misticpay.com/api"
P_NAME, P_PRICE, P_DESC, P_PHOTO, P_STOCK_MODE, P_STOCK = range(6)
QTY, STOCK_ADD, CPF, MP_CODE, MP_PUBLIC, MP_PRIVATE, MI_CODE, MI_PUBLIC, MI_PRIVATE = range(10, 19)


class Row(dict):
    def __getitem__(self, key):
        return list(self.values())[key] if isinstance(key, int) else super().__getitem__(key)

def row_factory(cursor):
    names = [c.name for c in cursor.description] if cursor.description else []
    return lambda values: Row(zip(names, values))

class DB:
    def __enter__(self):
        self.c = psycopg.connect(os.environ['DATABASE_URL'], row_factory=row_factory)
        return self
    def __exit__(self, *args):
        try: self.c.__exit__(*args)
        finally: self.c.close()
    def execute(self, sql, args=()):
        sql = sql.replace('?', '%s')
        if sql.startswith('INSERT OR REPLACE INTO settings'):
            sql = 'INSERT INTO settings(key,value) VALUES(%s,%s) ON CONFLICT(key) DO UPDATE SET value=EXCLUDED.value'
        return self.c.execute(sql, args)
    def executemany(self, sql, args):
        with self.c.cursor() as cur: cur.executemany(sql.replace('?', '%s'), args)

def db(): return DB()

def init_db():
    with db() as c:
        c.execute("CREATE TABLE IF NOT EXISTS products(id SERIAL PRIMARY KEY,name TEXT NOT NULL,price_cents INTEGER NOT NULL,description TEXT NOT NULL,photo_file_id TEXT,stock_mode TEXT NOT NULL DEFAULT 'finite',active INTEGER NOT NULL DEFAULT 1,created_at TEXT NOT NULL)")
        c.execute("CREATE TABLE IF NOT EXISTS stock(id SERIAL PRIMARY KEY,product_id INTEGER NOT NULL REFERENCES products(id),content TEXT NOT NULL,delivered INTEGER NOT NULL DEFAULT 0)")
        c.execute("CREATE TABLE IF NOT EXISTS orders(id TEXT PRIMARY KEY,product_id INTEGER NOT NULL REFERENCES products(id),buyer_id BIGINT NOT NULL,quantity INTEGER NOT NULL,total_cents INTEGER NOT NULL,status TEXT NOT NULL,payment_id TEXT,created_at TEXT NOT NULL)")
        c.execute("CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY,value TEXT NOT NULL)")
        c.execute("CREATE TABLE IF NOT EXISTS sessions(id BIGINT PRIMARY KEY,data TEXT NOT NULL)")
        c.execute("ALTER TABLE orders ADD COLUMN IF NOT EXISTS gateway TEXT")

def money(cents): return f"R$ {cents / 100:.2f}".replace('.', ',')
def is_admin(update): return bool(update.effective_user and update.effective_user.id == ADMIN_ID)
def setting(key):
    with db() as c:
        r = c.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    return r['value'] if r else ''
def set_setting(key, value):
    with db() as c: c.execute("INSERT OR REPLACE INTO settings(key,value) VALUES(?,?)", (key, value))
def mp_ready(): return bool(setting('mp_access_token') and setting('mp_code'))
def mi_ready(): return bool(setting('mi_public_id') and setting('mi_private_id') and setting('mi_code'))


def home_keyboard(): return InlineKeyboardMarkup([[InlineKeyboardButton('Ver produtos', callback_data='products')],[InlineKeyboardButton('Painel ADM', callback_data='admin')]])
def admin_keyboard(): return InlineKeyboardMarkup([[InlineKeyboardButton('Criar produto', callback_data='adm:create')],[InlineKeyboardButton('Gerenciar produtos', callback_data='adm:manage')],[InlineKeyboardButton('Cadastrar Mercado Pago', callback_data='adm:mp')],[InlineKeyboardButton('Cadastrar MisticPay', callback_data='adm:mi')],[InlineKeyboardButton('Voltar', callback_data='home')]])
def products_keyboard():
    with db() as c: rows = c.execute('SELECT id,name,price_cents FROM products WHERE active=1 ORDER BY id DESC').fetchall()
    return InlineKeyboardMarkup([[InlineKeyboardButton(f"{r['name']} — {money(r['price_cents'])}", callback_data=f"buy:{r['id']}")] for r in rows] + [[InlineKeyboardButton('Voltar', callback_data='home')]])


async def start(update, context):
    context.user_data.clear(); await update.message.reply_text('Bem-vindo! Escolha uma opção:', reply_markup=home_keyboard())


async def buttons(update, context):
    q = update.callback_query; await q.answer(); data = q.data
    if data == 'home': await q.edit_message_text('Escolha uma opção:', reply_markup=home_keyboard())
    elif data == 'products':
        with db() as c: n = c.execute('SELECT COUNT(*) FROM products WHERE active=1').fetchone()[0]
        await q.edit_message_text('Nenhum produto disponível.' if not n else 'Produtos disponíveis:', reply_markup=None if not n else products_keyboard())
    elif data == 'admin':
        await q.edit_message_text('Acesso negado.' if not is_admin(update) else 'Painel ADM', reply_markup=None if not is_admin(update) else admin_keyboard())
    elif data.startswith('buy:'):
        pid = int(data.split(':')[1])
        with db() as c: p = c.execute('SELECT * FROM products WHERE id=? AND active=1', (pid,)).fetchone()
        if not p: return await q.edit_message_text('Produto não encontrado.')
        context.user_data.update(buy_product=pid, state=QTY)
        caption = f"*{p['name']}*\n{p['description']}\nPreço unitário: {money(p['price_cents'])}\n\nDigite a quantidade:"
        if p['photo_file_id']:
            await q.message.reply_photo(p['photo_file_id'], caption=caption, parse_mode=ParseMode.MARKDOWN)
            await q.edit_message_text('A imagem do produto foi enviada acima. Digite a quantidade:')
        else: await q.edit_message_text(caption, parse_mode=ParseMode.MARKDOWN)
    elif data == 'adm:create':
        if not is_admin(update): return await q.edit_message_text('Acesso negado.')
        context.user_data.clear(); context.user_data['state'] = P_NAME; await q.edit_message_text('Digite o nome do produto:')
    elif data == 'adm:manage':
        if not is_admin(update): return await q.edit_message_text('Acesso negado.')
        with db() as c: rows = c.execute("SELECT p.*, (SELECT COUNT(*) FROM stock s WHERE s.product_id=p.id AND s.delivered=0) qtd FROM products p WHERE p.active=1 ORDER BY p.id DESC").fetchall()
        kb = [[InlineKeyboardButton(f"{r['name']} | estoque: {'∞' if r['stock_mode']=='infinite' else r['qtd']}", callback_data=f"manage:{r['id']}")] for r in rows] + [[InlineKeyboardButton('Voltar', callback_data='admin')]]
        await q.edit_message_text('Nenhum produto cadastrado.' if not rows else 'Gerenciar produtos:', reply_markup=InlineKeyboardMarkup(kb))
    elif data.startswith('manage:'):
        if not is_admin(update): return await q.edit_message_text('Acesso negado.')
        pid = int(data.split(':')[1])
        with db() as c:
            p = c.execute('SELECT * FROM products WHERE id=?', (pid,)).fetchone(); qtd = c.execute('SELECT COUNT(*) FROM stock WHERE product_id=? AND delivered=0', (pid,)).fetchone()[0]
        await q.edit_message_text(f"*{p['name']}*\nPreço: {money(p['price_cents'])}\nEstoque: {'infinito' if p['stock_mode']=='infinite' else qtd}", parse_mode=ParseMode.MARKDOWN, reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton('Adicionar estoque', callback_data=f'stockadd:{pid}'),InlineKeyboardButton('Remover estoque', callback_data=f'stockdel:{pid}')],[InlineKeyboardButton('Desativar produto', callback_data=f'disable:{pid}')],[InlineKeyboardButton('Voltar', callback_data='adm:manage')]]))
    elif data.startswith('stockadd:'):
        if not is_admin(update): return await q.edit_message_text('Acesso negado.')
        context.user_data.update(stock_product=int(data.split(':')[1]), state=STOCK_ADD); await q.edit_message_text('Envie os itens separados por ¢. Exemplo: item1¢item2¢item3')
    elif data.startswith('stockdel:'):
        if not is_admin(update): return await q.edit_message_text('Acesso negado.')
        with db() as c: c.execute('DELETE FROM stock WHERE product_id=? AND delivered=0', (int(data.split(':')[1]),))
        await q.edit_message_text('Estoque disponível removido.', reply_markup=admin_keyboard())
    elif data.startswith('disable:'):
        if not is_admin(update): return await q.edit_message_text('Acesso negado.')
        with db() as c: c.execute('UPDATE products SET active=0 WHERE id=?', (int(data.split(':')[1]),))
        await q.edit_message_text('Produto desativado.', reply_markup=admin_keyboard())
    elif data == 'adm:mp':
        if not is_admin(update): return await q.edit_message_text('Acesso negado.')
        context.user_data.clear(); context.user_data['state'] = MP_CODE; await q.edit_message_text('Digite o código/nome de identificação desta integração:')
    elif data == 'adm:mi':
        if not is_admin(update): return await q.edit_message_text('Acesso negado.')
        context.user_data.clear(); context.user_data['state'] = MI_CODE; await q.edit_message_text('Digite o código/nome de identificação desta integração:')


async def text_flow(update, context):
    state = context.user_data.get('state')
    if state not in (QTY, CPF) and not is_admin(update): return
    text = (update.message.text or '').strip()
    if state == QTY:
        try: qty = int(text); assert qty > 0
        except: return await update.message.reply_text('Digite uma quantidade inteira maior que zero.')
        pid = context.user_data['buy_product']
        with db() as c: p = c.execute('SELECT * FROM products WHERE id=? AND active=1', (pid,)).fetchone(); available = c.execute('SELECT COUNT(*) FROM stock WHERE product_id=? AND delivered=0', (pid,)).fetchone()[0]
        if not p: return await update.message.reply_text('Produto indisponível.')
        if p['stock_mode'] == 'finite' and qty > available: return await update.message.reply_text(f'Estoque insuficiente. Disponível: {available}.')
        context.user_data.update(buy_quantity=qty, state=CPF); return await update.message.reply_text('Informe o CPF do pagador, somente 11 números, sem pontos ou traço:')
    if state == CPF:
        cpf = ''.join(x for x in text if x.isdigit())
        if len(cpf) != 11: return await update.message.reply_text('CPF inválido. Informe exatamente 11 números:')
        if not mp_ready() and not mi_ready(): return await update.message.reply_text('Cadastre o Mercado Pago ou a MisticPay no Painel ADM antes de vender.')
        pid, qty = context.user_data['buy_product'], context.user_data['buy_quantity']
        with db() as c: p = c.execute('SELECT * FROM products WHERE id=? AND active=1', (pid,)).fetchone()
        order = str(uuid.uuid4())
        gateway = setting("gateway") or ("mercadopago" if mp_ready() else "misticpay")
        with db() as c: c.execute("INSERT INTO orders(id,product_id,buyer_id,quantity,total_cents,status,payment_id,created_at,gateway) VALUES(?,?,?,?,?,'pending',NULL,?,?)", (order,pid,update.effective_user.id,qty,p['price_cents']*qty,datetime.now(timezone.utc).isoformat(), gateway))
        payment = await (create_mp_payment(order, p['name'], p['price_cents']*qty, update.effective_user.full_name, cpf) if gateway == "mercadopago" else create_mistic_payment(order, p['name'], p['price_cents']*qty, update.effective_user.full_name, cpf))
        if not payment: return await update.message.reply_text('Não foi possível criar o pagamento. Verifique o Access Token do Mercado Pago.')
        context.user_data.clear(); await update.message.reply_text(f"Pedido: {order}\nValor: {money(p['price_cents']*qty)}\n\nPague pelo PIX abaixo:\n{payment}\n\nO estoque será enviado automaticamente após a aprovação.")
    elif state == MP_CODE and is_admin(update): context.user_data['mp_code'] = text; context.user_data['state'] = MP_PRIVATE; await update.message.reply_text('Digite o Access Token de pagamento do Mercado Pago:')
    elif state == MP_PRIVATE and is_admin(update):
        set_setting('mp_code', context.user_data['mp_code']); set_setting('mp_access_token', text); set_setting('gateway','mercadopago'); context.user_data.clear(); await update.message.reply_text('Mercado Pago cadastrado e ativado.', reply_markup=admin_keyboard())
    elif state == MI_CODE and is_admin(update): context.user_data['mi_code'] = text; context.user_data['state'] = MI_PUBLIC; await update.message.reply_text('Digite o token/ID público da MisticPay:')
    elif state == MI_PUBLIC and is_admin(update): context.user_data['mi_public'] = text; context.user_data['state'] = MI_PRIVATE; await update.message.reply_text('Digite o token/ID privado da MisticPay:')
    elif state == MI_PRIVATE and is_admin(update):
        set_setting('mi_code', context.user_data['mi_code']); set_setting('mi_public_id', context.user_data['mi_public']); set_setting('mi_private_id', text); set_setting('gateway','misticpay'); context.user_data.clear(); await update.message.reply_text('MisticPay cadastrada e ativada.', reply_markup=admin_keyboard())
    elif state == P_NAME: context.user_data.update(name=text,state=P_PRICE); await update.message.reply_text('Digite o preço em reais, por exemplo: 19,90')
    elif state == P_PRICE:
        try: cents = int(round(float(text.replace(',','.'))*100)); assert cents > 0
        except: return await update.message.reply_text('Preço inválido.')
        context.user_data.update(price=cents,state=P_DESC); await update.message.reply_text('Digite a descrição:')
    elif state == P_DESC: context.user_data.update(desc=text,state=P_PHOTO); await update.message.reply_text("Envie a foto do produto, ou digite 'sem foto':")
    elif state == P_PHOTO and text.lower() == 'sem foto': context.user_data.update(photo=None,state=P_STOCK_MODE); await update.message.reply_text('O estoque será finito ou infinito?')
    elif state == P_STOCK_MODE:
        if text.lower() not in ('finito','infinito'): return await update.message.reply_text('Responda finito ou infinito.')
        context.user_data.update(mode='finite' if text.lower()=='finito' else 'infinite',state=P_STOCK if text.lower()=='finito' else None)
        await update.message.reply_text('Envie os itens separados por ¢.') if text.lower()=='finito' else await finish_product(update,context,'')
    elif state == P_STOCK: await finish_product(update,context,text)
    elif state == STOCK_ADD:
        pid=context.user_data['stock_product']; items=[x.strip() for x in text.split('¢') if x.strip()]
        with db() as c: c.executemany('INSERT INTO stock(product_id,content) VALUES(?,?)',[(pid,x) for x in items])
        context.user_data.clear(); await update.message.reply_text(f'{len(items)} item(ns) adicionado(s).',reply_markup=admin_keyboard())


async def photo_flow(update, context):
    if context.user_data.get('state') != P_PHOTO or not is_admin(update): return
    context.user_data.update(photo=update.message.photo[-1].file_id,state=P_STOCK_MODE); await update.message.reply_text('O estoque será finito ou infinito?')


async def finish_product(update,context,stock_text):
    d=context.user_data
    with db() as c:
        cur=c.execute('INSERT INTO products(name,price_cents,description,photo_file_id,stock_mode,created_at) VALUES(?,?,?,?,?,?) RETURNING id',(d['name'],d['price'],d['desc'],d.get('photo'),d['mode'],datetime.now(timezone.utc).isoformat())); pid=cur.fetchone()[0]
        if d['mode']=='finite': c.executemany('INSERT INTO stock(product_id,content) VALUES(?,?)',[(pid,x) for x in stock_text.split('¢') if x.strip()])
    context.user_data.clear(); await update.message.reply_text('Produto criado com sucesso.',reply_markup=admin_keyboard())


async def create_mp_payment(order, description, cents, name, cpf):
    headers={'Authorization':f"Bearer {setting('mp_access_token')}",'Content-Type':'application/json','X-Idempotency-Key':order}
    payload={'transaction_amount':cents/100,'description':description,'payment_method_id':'pix','external_reference':order,'notification_url':os.environ['PUBLIC_URL'].rstrip('/')+'/payment','payer':{'email':f'telegram-{order[:12]}@example.com','first_name':name[:60],'identification':{'type':'CPF','number':cpf}}}
    async with httpx.AsyncClient(timeout=25) as client:
        r=await client.post(MP_BASE+'/v1/payments',json=payload,headers=headers)
        if r.status_code >= 300: log.error('Mercado Pago HTTP %s',r.status_code); return None
        data=r.json(); payment_id=str(data['id'])
    with db() as c: c.execute('UPDATE orders SET payment_id=? WHERE id=?',(payment_id,order))
    return data.get('point_of_interaction',{}).get('transaction_data',{}).get('qr_code') or data.get('point_of_interaction',{}).get('transaction_data',{}).get('ticket_url')


async def create_mistic_payment(order, description, cents, name, cpf):
    payload={'amount':cents/100,'payerName':name[:100] or 'Cliente','payerDocument':cpf,'transactionId':order,'description':description[:200]}
    headers={'ci':setting('mi_public_id'),'cs':setting('mi_private_id'),'Content-Type':'application/json'}
    async with httpx.AsyncClient(timeout=25) as client:
        r=await client.post(MISTIC_BASE+'/transactions/create',json=payload,headers=headers)
        if r.status_code >= 300: log.error('MisticPay HTTP %s',r.status_code); return None
        data=r.json().get('data',r.json()); payment_id=str(data.get('transactionId',order))
    with db() as c: c.execute('UPDATE orders SET payment_id=? WHERE id=?',(payment_id,order))
    return data.get('copyPaste') or data.get('qrcodeUrl') or data.get('qrCodeBase64')


async def check_payments(context):
    with db() as c: orders=c.execute("SELECT * FROM orders WHERE status='pending' AND payment_id IS NOT NULL").fetchall()
    async with httpx.AsyncClient(timeout=20) as client:
        for o in orders:
            if o['gateway'] == 'misticpay':
                r=await client.post(MISTIC_BASE+'/transactions/check',json={'transactionId':o['payment_id']},headers={'ci':setting('mi_public_id'),'cs':setting('mi_private_id'),'Content-Type':'application/json'})
                status=r.json().get('transaction',{}).get('transactionState') if r.status_code == 200 else None
                approved=status == 'COMPLETO'
            else:
                r=await client.get(f"{MP_BASE}/v1/payments/{o['payment_id']}",headers={'Authorization':f"Bearer {setting('mp_access_token')}"})
                status=r.json().get('status') if r.status_code == 200 else None
                approved=status == 'approved'
            if approved: await deliver_order(context,o['id'])
            elif status in ('rejected','cancelled','refunded'): 
                with db() as c: c.execute('UPDATE orders SET status=? WHERE id=?',(status,o['id']))


async def deliver_order(context, order_id):
    with db() as c:
        o=c.execute('SELECT * FROM orders WHERE id=? AND status=\'pending\' FOR UPDATE',(order_id,)).fetchone()
        if not o: return
        if o['quantity'] > c.execute('SELECT COUNT(*) FROM stock WHERE product_id=? AND delivered=0',(o['product_id'],)).fetchone()[0] and c.execute('SELECT stock_mode FROM products WHERE id=?',(o['product_id'],)).fetchone()['stock_mode']=='finite': return
        items=[]
        p=c.execute('SELECT name,stock_mode FROM products WHERE id=?',(o['product_id'],)).fetchone()
        if p['stock_mode']=='finite':
            rows=c.execute('SELECT id,content FROM stock WHERE product_id=? AND delivered=0 ORDER BY id LIMIT ? FOR UPDATE',(o['product_id'],o['quantity'])).fetchall()
            if len(rows) != o['quantity']: return
            for row in rows: c.execute('UPDATE stock SET delivered=1 WHERE id=?',(row['id'],)); items.append(row['content'])
        c.execute("UPDATE orders SET status='approved' WHERE id=?",(order_id,))
    text='\n'.join(items) if items else 'Produto digital liberado. Consulte o administrador para a entrega.'
    await context.bot.send_message(o['buyer_id'],f"Pagamento aprovado! Produto: {p['name']}\n\n{text}")


async def errors(update, context): log.exception('Erro no bot',exc_info=context.error)


def build_app():
    app=Application.builder().token(BOT_TOKEN).build()
    app.add_handler(CommandHandler('start',start))
    app.add_handler(CallbackQueryHandler(buttons))
    app.add_handler(MessageHandler(filters.PHOTO,photo_flow))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND,text_flow))
    app.add_error_handler(errors)
    return app
