# Worker: واجهة تليجرام

Webhook بسيط على Cloudflare Workers (الخطة المجانية) بيحوّل أوامر تليجرام لتشغيل GitHub Actions.

## النشر (٣ خطوات)

```bash
cd worker
npx wrangler deploy
npx wrangler secret put BOT_TOKEN       # توكن البوت من BotFather
npx wrangler secret put GH_TOKEN        # GitHub token بصلاحية repo + workflow
npx wrangler secret put GH_REPO         # gabr717/radio-recorder
npx wrangler secret put WEBHOOK_SECRET  # أي نص عشوائي
npx wrangler secret put ALLOWED_CHAT_ID # آيدي شات محمد
```

بعد النشر اضبط الـwebhook:

```bash
curl "https://api.telegram.org/bot<BOT_TOKEN>/setWebhook?url=https://<worker>.workers.dev/telegram/<WEBHOOK_SECRET>"
```

## الأوامر

- `/start` → قايمة الإذاعات كأزرار
- اختيار إذاعة → أزرار المدة (٢ / ١٠ / ٣٠ / ٦٠ / ١٨٠ / ٣٠٠ / ٤٢٠ دقيقة)
- `/record quran_cairo 60`
- أو رسالة فيها رابط بث + مدة: `https://example.com/live.mp3 30`
