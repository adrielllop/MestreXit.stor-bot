# MestreXit — Vercel

Versão adaptada para Flask/webhook e PostgreSQL persistente (não exige Firebase).
1. Crie um banco PostgreSQL (por exemplo Neon) e copie a URL de conexão.
2. Envie os arquivos desta pasta para a raiz de um repositório privado GitHub.
3. Importe na Vercel, selecione Flask se disponível ou Python, deixe a raiz do projeto padrão.
4. Configure BOT_TOKEN (novo token do BotFather), ADMIN_TELEGRAM_ID (8646015281), DATABASE_URL (URL PostgreSQL), WEBHOOK_SECRET (string aleatória longa com letras, números, hífen ou sublinhado), CRON_SECRET (outra string aleatória longa), PUBLIC_URL (https://seu-projeto.vercel.app). Faça Deploy; ajuste PUBLIC_URL para o domínio real e redeploy se necessário.
5. Registre o webhook em um terminal, substituindo os valores:
   curl -X POST "https://api.telegram.org/bot$BOT_TOKEN/setWebhook" --data-urlencode "url=$PUBLIC_URL/webhook" --data-urlencode "secret_token=$WEBHOOK_SECRET"
6. Envie /start ao bot. Configure o gateway pelo painel ADM em conversa privada.
7. Mercado Pago: a URL de notificação é /payment. MisticPay: configure notificações para essa mesma URL se o provedor oferecer suporte. Alternativamente, um agendador externo deve chamar GET /check com Authorization: Bearer <CRON_SECRET>. Não há processo contínuo na Vercel.

Limitações: não foram executados testes reais com Telegram, PostgreSQL, Vercel ou pagamentos. A API MisticPay original foi mantida sem validação externa. O bot original não tem entrega automática de conteúdo para estoque infinito (encaminha ao administrador), edição de produto nem termos de reembolso; não foram adicionados nesta adaptação. Estoque finito não é reservado antes do pagamento; não use em produção antes de testar e corrigir a reserva e recuperação de falhas de entrega. O plano de hospedagem deve permitir uso comercial. Revogue o token antigo antes de publicar. Não exponha credenciais ou banco publicamente.
