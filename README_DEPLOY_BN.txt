GROUP PROTECTOR — RENDER WEBHOOK BUILD

ফাইল:
- group_protector_hosted.py
- requirements.txt
- render.yaml

এই প্যাকেজে:
1) গ্রুপে /start বা /help দিলে কন্ট্রোল Reply Keyboard দেখানো হবে না; পুরোনো keyboard সরানোর নির্দেশ পাঠানো হবে।
2) কন্ট্রোল প্যানেল ব্যক্তিগত ইনবক্সে থাকবে। গ্রুপে /panel দিলে বট DM-এ যেতে বলবে।
3) গ্রুপ অ্যাডমিন যাচাইয়ের negative result cache করা হয় না; নতুন অ্যাডমিনকে ভুল করে আটকে রাখার সম্ভাবনা কমে।
4) Verification Channel এবং Join Button URL আলাদা। Join Button-এ HTTP/HTTPS Telegram channel/group/bot বা website URL দেওয়া যায়।
5) স্বয়ংক্রিয় verification কেবল আলাদাভাবে সেট করা Verification Channel-এর সদস্যপদ যাচাই করে। অন্য কোনো website/bot/group link-এ শুধু পাঠানো যাবে; সেটির membership বট স্বয়ংক্রিয়ভাবে যাচাই করতে পারবে না।
6) নতুন সদস্যের verification success এবং NEED TEAM / NEED PLAYER প্রশ্ন গ্রুপেই একবার দেখাবে। Role জমা দেওয়ার পর একই সদস্যের বাটন দিয়ে দ্বিতীয়বার request করা যাবে না।
7) Render-এ polling নয়, webhook ব্যবহার করা হয়েছে। Startup-এ get_me() দিয়ে token যাচাই করে log লেখা হয়।

Render Environment Variables (Dashboard → Service → Environment):
- BOT_TOKEN = BotFather থেকে নেওয়া বৈধ বর্তমান bot token
- WEBHOOK_URL = Render service-এর আসল HTTPS URL; শেষে /telegram যোগ করবে না
  উদাহরণ ফরম্যাট: https://your-service-name.onrender.com
- WEBHOOK_SECRET = 32–256 অক্ষরের letters/numbers/_/- secret

গুরুত্বপূর্ণ:
- আগের BotFather token যদি কোথাও প্রকাশ হয়ে থাকে, সেটি BotFather-এ revoke করে একবার নতুন token তৈরি করো। নতুন token কাউকে পাঠাবে না; শুধু Render-এর BOT_TOKEN Environment Variable-এ বসাবে।
- পরবর্তীতে সাধারণ deploy/restart-এর জন্য token বদলানোর দরকার নেই। Render log-এ InvalidToken/Unauthorized দেখালে BOT_TOKEN value বা revoked token পরীক্ষা করো।
- বটকে গ্রুপে Admin করে Restrict Members permission দিতে হবে।
- Verification Channel-এও বটকে Admin করতে হবে, যাতে getChatMember ও channel membership update কাজ করে।
- Render Free service নিষ্ক্রিয় থাকলে sleep করতে পারে; তাই 24/7 instant uptime নিশ্চিত নয়। Free plan-এ sleep হওয়া আর InvalidToken একই সমস্যা নয়।
- এই build group settings JSON ফাইলে রাখে। Render-এর ephemeral filesystem-এ deploy/recreate হলে settings/pending verification হারাতে পারে। স্থায়ী ডেটার জন্য external database বা persistent storage যুক্ত করতে হবে।

Deploy:
1) GitHub repository-তে group_protector_hosted.py, requirements.txt এবং render.yaml replace করো।
2) Render service-এর Environment-এ উপরের তিনটি variable ঠিকভাবে বসাও।
3) WEBHOOK_URL-এ Render dashboard-এর service URL দাও; /telegram লিখবে না।
4) Manual Deploy → Deploy latest commit চালাও।
5) Logs-এ “Telegram authentication successful” এবং “GROUP PROTECTOR WEBHOOK ACTIVE” আছে কিনা দেখো।
6) Telegram-এ বটকে গ্রুপ ও verification channel-এ প্রয়োজনীয় Admin permission দাও।
