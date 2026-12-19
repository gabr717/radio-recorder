/**
 * radio-recorder Telegram interface (Cloudflare Worker, webhook mode, free plan).
 *
 * Telegram -> Worker -> GitHub Actions (workflow_dispatch) -> recording -> gofile -> Telegram
 *
 * Required secrets (wrangler secret put ...):
 *   BOT_TOKEN       Telegram bot token from @BotFather
 *   GH_TOKEN        GitHub token with `repo` + `workflow` (dispatch + read runs)
 *   GH_REPO         e.g. gabr717/radio-recorder
 *   WEBHOOK_SECRET  random string, part of the webhook URL path
 * Optional vars:
 *   ALLOWED_CHAT_ID only answer this chat id (recommended)
 *   WORKFLOW_FILE   default record.yml
 */

const STATIONS = [
  ["quran_misrquran", "القرآن الكريم — misrquran"],
  ["quran_lebanon", "القرآن الكريم — لبنان"],
  ["quran_saudi", "القرآن الكريم — السعودية"],
];

const DURATIONS = [
  [0.5, "٣٠ ثانية"],
  [1, "دقيقة"],
  [2, "دقيقتين"],
  [10, "١٠ دقايق"],
  [30, "٣٠ دقيقة"],
  [60, "ساعة"],
  [180, "٣ ساعات"],
  [300, "٥ ساعات"],
  [420, "٧ ساعات"],
];

const json = (obj, status = 200) =>
  new Response(JSON.stringify(obj), { status, headers: { "content-type": "application/json" } });

const extractUrl = (text) => {
  const m = String(text || "").match(/https?:\/\/\S+/);
  return m ? m[0] : "";
};

const tg = async (env, method, payload) => {
  const r = await fetch(`https://api.telegram.org/bot${env.BOT_TOKEN}/${method}`, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify(payload),
  });
  return r.json();
};

const stationName = (id) => (STATIONS.find((s) => s[0] === id) || [id, id])[1];

const stationKeyboard = () => {
  const rows = [];
  for (let i = 0; i < STATIONS.length; i += 2) {
    rows.push(
      STATIONS.slice(i, i + 2).map(([id, name]) => ({
        text: name,
        callback_data: `s:${id}`,
      })),
    );
  }
  rows.push([{ text: "🔗 رابط بث مباشر", callback_data: "url" }]);
  return { inline_keyboard: rows };
};

const durationKeyboard = (station) => {
  const buttons = DURATIONS.map(([value, label]) => ({
    text: label,
    callback_data: `d:${station}:${value}`,
  }));
  const rows = [];
  for (let i = 0; i < buttons.length; i += 3) rows.push(buttons.slice(i, i + 3));
  rows.push([{ text: "🔙 الإذاعات", callback_data: "home" }]);
  return { inline_keyboard: rows };
};

async function dispatch(env, { station, url, minutes, notify }) {
  const r = await fetch(
    `https://api.github.com/repos/${env.GH_REPO}/actions/workflows/${env.WORKFLOW_FILE || "record.yml"}/dispatches`,
    {
      method: "POST",
      headers: {
        authorization: `Bearer ${env.GH_TOKEN}`,
        accept: "application/vnd.github+json",
        "content-type": "application/json",
        "user-agent": "radio-recorder-worker",
      },
      body: JSON.stringify({
        ref: "main",
        inputs: {
          station: station || "quran_cairo",
          url: url || "",
          minutes: String(minutes),
          notify: notify ? "true" : "false",
          label: "",
        },
      }),
    },
  );
  if (r.status !== 204) {
    return { ok: false, status: r.status, body: (await r.text()).slice(0, 300) };
  }
  return { ok: true };
}

async function handleUpdate(env, update) {
  const msg = update.message;
  const cb = update.callback_query;

  if (cb) {
    const chatId = cb.message.chat.id;
    await tg(env, "answerCallbackQuery", { callback_query_id: cb.id });
    const data = cb.data || "";
    if (data === "home") {
      return tg(env, "sendMessage", {
        chat_id: chatId,
        text: "اختار الإذاعة:",
        reply_markup: stationKeyboard(),
      });
    }
    if (data === "url") {
      return tg(env, "sendMessage", {
        chat_id: chatId,
        text: "ابعت رابط البث لوحده، وأنا هعرضلك المدد. (أو ابعته ومعاه المدة في رسالة واحدة: رابط 60)",
      });
    }
    if (data.startsWith("s:")) {
      const station = data.slice(2);
      return tg(env, "sendMessage", {
        chat_id: chatId,
        text: `اختار المدة لـ${stationName(station)}:`,
        reply_markup: durationKeyboard(station),
      });
    }
    if (data.startsWith("d:")) {
      const [, station, minutes] = data.split(":");
      if (station === "url") {
        // the url travels in the text of the message that carries these buttons
        const url = extractUrl((cb.message && cb.message.text) || "");
        if (!url) {
          return tg(env, "sendMessage", { chat_id: chatId, text: "مش لاقي الرابط، ابعته تاني." });
        }
        const res = await dispatch(env, { station: "", url, minutes: Number(minutes), notify: true });
        const eta = Math.ceil(Number(minutes) + 2);
        return tg(env, "sendMessage", {
          chat_id: chatId,
          text: res.ok
            ? `بدأ التسجيل من الرابط — ${minutes} دقيقة.\nالمتوقع خلال ~${eta} دقيقة.`
            : `مش قادر أبدأ التسجيل (خطأ ${res.status}). جرّب تاني.`,
        });
      }
      const res = await dispatch(env, { station, minutes: Number(minutes), notify: true });
      return tg(env, "sendMessage", {
        chat_id: chatId,
        text: res.ok
          ? `بدأ التسجيل: ${stationName(station)} — ${minutes} دقيقة.\nهيوصلك اللينك هنا أول ما يخلص.`
          : `مش قادر أبدأ التسجيل (خطأ ${res.status}). جرّب تاني.`,
      });
    }
  }

  if (!msg || !msg.text) return { ok: true };
  const chatId = msg.chat.id;
  if (env.ALLOWED_CHAT_ID && String(chatId) !== String(env.ALLOWED_CHAT_ID)) {
    return { ok: true };
  }
  const text = msg.text.trim();

  if (text.startsWith("/start") || text === "/stations") {
    return tg(env, "sendMessage", {
      chat_id: chatId,
      text: "بوت تسجيل الإذاعات 🎙\nاختار إذاعة من القايمة، وبعدها المدة.",
      reply_markup: stationKeyboard(),
    });
  }

  if (text.startsWith("/record")) {
    // /record quran_cairo 60
    const parts = text.split(/\s+/).slice(1);
    const station = parts[0];
    const minutes = Number(parts[1] || 60);
    if (!station || !minutes) {
      return tg(env, "sendMessage", { chat_id: chatId, text: "استخدم: /record quran_cairo 60" });
    }
    const res = await dispatch(env, { station, minutes, notify: true });
    return tg(env, "sendMessage", {
      chat_id: chatId,
      text: res.ok ? `بدأ التسجيل: ${stationName(station)} — ${minutes} دقيقة.` : `فشل البدء (${res.status}).`,
    });
  }

  // free text: a stream url + minutes records straight away
  const m = text.match(/(https?:\/\/\S+)\s+(\d+(?:\.\d+)?)/);
  if (m) {
    const res = await dispatch(env, { station: "", url: m[1], minutes: Number(m[2]), notify: true });
    return tg(env, "sendMessage", {
      chat_id: chatId,
      text: res.ok ? `بدأ التسجيل من الرابط — ${m[2]} دقيقة.` : `فشل البدء (${res.status}).`,
    });
  }

  // a url on its own: ask for the duration with the same buttons as the stations
  const lone = extractUrl(text);
  if (lone && text.trim().split(/\s+/).length === 1) {
    return tg(env, "sendMessage", {
      chat_id: chatId,
      text: `اختار المدة للرابط:\n${lone}`,
      reply_markup: durationKeyboard("url"),
      disable_web_page_preview: true,
    });
  }

  return tg(env, "sendMessage", {
    chat_id: chatId,
    text: "مش فاهم. ابعت /start لاختيار إذاعة، أو رابط بث ومدة، مثال:\nhttps://example.com/live.mp3 30",
  });
}

export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    if (request.method === "GET" && url.pathname === "/") {
      return new Response("radio-recorder worker: ok\n", { status: 200 });
    }
    // Delivery from the GitHub Action: the workflow posts the file here and this worker
    // sends it from the radio bot, so everything the user sees comes from one bot.
    if (request.method === "POST" && env.WEBHOOK_SECRET && url.pathname === `/notify/${env.WEBHOOK_SECRET}`) {
      const ct = request.headers.get("content-type") || "";
      let chatId, text, file;
      if (ct.includes("multipart/form-data")) {
        const form = await request.formData();
        chatId = form.get("chat_id");
        text = String(form.get("text") || "");
        file = form.get("file");
      } else {
        const body = await request.json();
        chatId = body.chat_id;
        text = String(body.text || "");
      }
      const chat = chatId || env.ALLOWED_CHAT_ID;
      if (file && typeof file === "object" && file.size && file.size <= 45 * 1024 * 1024) {
        const fd = new FormData();
        fd.append("chat_id", String(chat));
        fd.append("caption", text.slice(0, 1000));
        fd.append("title", file.name || "recording");
        fd.append("audio", file, file.name || "recording.mp3");
        const r = await fetch(`https://api.telegram.org/bot${env.BOT_TOKEN}/sendAudio`, { method: "POST", body: fd });
        const jr = await r.json();
        if (jr.ok) return json({ ok: true, sent: "audio", message_id: jr.result && jr.result.message_id });
        console.log("sendAudio failed", JSON.stringify(jr).slice(0, 300));
      }
      const res = await tg(env, "sendMessage", { chat_id: String(chat), text: text.slice(0, 4000) });
      return json(res);
    }

    // One-time self-setup: registers this worker as the bot's webhook and reports the bot identity.
    if (request.method === "GET" && env.WEBHOOK_SECRET && url.pathname === `/admin/${env.WEBHOOK_SECRET}/setup`) {
      const hook = `https://${url.host}/telegram/${env.WEBHOOK_SECRET}`;
      const set = await tg(env, "setWebhook", {
        url: hook,
        allowed_updates: ["message", "callback_query"],
        drop_pending_updates: true,
      });
      const me = await tg(env, "getMe", {});
      const info = await tg(env, "getWebhookInfo", {});
      return new Response(JSON.stringify({ hook, set, me: me.result, webhook: info.result }, null, 2), {
        status: 200,
        headers: { "content-type": "application/json" },
      });
    }
    if (request.method !== "POST") return new Response("method not allowed", { status: 405 });
    if (env.WEBHOOK_SECRET && url.pathname !== `/telegram/${env.WEBHOOK_SECRET}`) {
      return new Response("not found", { status: 404 });
    }
    let update;
    try {
      update = await request.json();
    } catch {
      return new Response("bad request", { status: 400 });
    }
    try {
      await handleUpdate(env, update);
    } catch (e) {
      // never fail the webhook: Telegram would retry
      console.error("handler error", e && e.stack ? e.stack : String(e));
    }
    return new Response("ok", { status: 200 });
  },
};
