GROUP PROTECTOR - RENDER FREE DEPLOY

Files: group_protector_hosted.py, requirements.txt, render.yaml

Render setup:
1. Create a private GitHub repository and upload these 3 files.
2. In Render, create a Blueprint from that repository.
3. Set BOT_TOKEN to a NEW BotFather token (never put it in source code).
4. Set WEBHOOK_URL to https://YOUR-SERVICE-NAME.onrender.com
5. Set WEBHOOK_SECRET to a random 40+ character string using only letters, numbers, _ and -.
6. Build command: pip install -r requirements.txt
   Start command: python group_protector_hosted.py
   Health check path: /health

IMPORTANT:
- Revoke the token exposed in the earlier source file and use a new token only in Render Environment settings.
- Render Free web services may sleep after inactivity and have ephemeral local storage. This is not guaranteed always-on hosting; JSON settings can be lost after restarts/redeploys.
- The bot must be admin in the group and channel, with permission to restrict members, delete messages, and receive chat_member updates.
- Existing settings require migrating group_settings.json separately; it was not included with the uploaded bot.py.
