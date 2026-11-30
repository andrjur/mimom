# Telegram Business keyword replies

Dedicated Telegram bot for explicit user-authored single-word triggers. The bot must have Business Mode enabled in BotFather and be connected by the account owner. It does not store incoming message text. Set TELEGRAM_BOT_TOKEN and TELEGRAM_BUSINESS_OWNER_ID in a server-owned root-only environment file; never put credentials in this repository.

When the owner ID is blank, the service enters discovery-only mode and sends no replies. After the owner connects the dedicated bot, the service logs the business account numeric ID. Put that ID in the server environment file and restart to enable replies. Limit Business permissions to replying and choose test chats first. A matching word from an incoming, fresh, private, non-forwarded user message is required; all other messages are ignored. No AI is involved. Each trigger is rate-limited per chat. Logs do not include message text.

The bot refuses to start polling if the bot token has a webhook configured. Do not use a token of a bot serving another application. The keyword responses are configured separately in /etc/indikov-telegram-business-keywords.json on the server. Outbound connectivity to Telegram API is required; on RU VDS it was not available during setup.
