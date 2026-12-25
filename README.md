# Bot de vendas Telegram

No AppMint, informe somente `BOT_TOKEN`, `ADMIN_TELEGRAM_ID=8646015281` e, opcionalmente, `DB_PATH`. As credenciais de pagamento são cadastradas pelo administrador dentro do bot.

## Gateways

No `/start`, entre em **Painel ADM**. É possível cadastrar:

- **Mercado Pago:** código de identificação e Access Token de pagamento.
- **MisticPay:** código de identificação, token/ID público e token/ID privado.

O último gateway cadastrado fica ativo para as novas vendas. O cliente escolhe o produto, informa quantidade e CPF, recebe o PIX e o bot consulta automaticamente o status. Só quando o pagamento estiver aprovado o estoque é baixado e enviado ao comprador. Para estoque finito, cada item é separado por `¢`.

## Instalação

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp ../bot.env.example .env
nano .env
python bot.py
```

Nunca publique o `.env`, o banco `bot.sqlite3`, Access Token, Client Secret ou token do Telegram.
