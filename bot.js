/**
 * ============================================================
 *   🤖 RUBK AI TELEGRAM BOT
 *   Модель: gpt-6.3-astra (OpenAI SDK) | Base URL: rubk.ai/v1
 *   ✨ Стриминг ответов, живой редактор сообщений, красивый дизайн
 * ============================================================
 *
 *  .env файл:
 *    BOT_TOKEN=токен_от_@BotFather
 *    RUBK_API_KEY=ключ_rubk.ai
 *
 *  Запуск:  npm install && npm start
 */

require("dotenv").config();
const { Bot, InlineKeyboard, InputFile } = require("grammy");
const OpenAI = require("openai");

/* ───────────────────────── КОНФИГ ───────────────────────── */

const BOT_TOKEN = process.env.BOT_TOKEN;
const RUBK_API_KEY = process.env.RUBK_API_KEY;
const BASE_URL = "https://a6api666.top/v1";
const MODEL = "gpt-6.2-sol";

const SYSTEM_PROMPT = `Ты — Astra 🌟, дружелюбный и умный ИИ-ассистент в Telegram.
Отвечай красиво: используй эмодзи по смыслу, структурируй ответ заголовками и списками.
Код всегда оформляй в блоки \`\`\` с указанием языка.`;

// Рантайм-настройки (меняются кнопками)
const CONFIG = {
  temperature: 0.8,
  historyLimit: 20,      // сколько последних сообщений помнить
  editInterval: 1200,    // мс между обновлениями стрима (Telegram любит ~1сек)
};

if (!BOT_TOKEN || !RUBK_API_KEY) {
  console.error(
    "❌ Нет BOT_TOKEN или RUBK_API_KEY!\n" +
    "   Создай файл .env:\n     BOT_TOKEN=...\n     RUBK_API_KEY=..."
  );
  process.exit(1);
}

const openai = new OpenAI({ apiKey: RUBK_API_KEY, baseURL: BASE_URL });
const bot = new Bot(BOT_TOKEN);

// История диалогов в памяти: { [chatId]: [{role, content}] }
const history = new Map();

/* ──────────────────────── УТИЛИТЫ ──────────────────────── */

const pad = (n) => String(n).padStart(2, "0");
const now = () => {
  const d = new Date();
  return `${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}`;
};

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

function getHistory(chatId) {
  if (!history.has(chatId)) history.set(chatId, []);
  return history.get(chatId);
}

function pushHistory(chatId, role, content) {
  const h = getHistory(chatId);
  h.push({ role, content });
  while (h.length > CONFIG.historyLimit) h.shift();
}

/** HTML-эскейп */
const esc = (s) => s.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");

/**
 * Конвертация markdown от модели → Telegram HTML.
 * Поддерживает: ```блоки```, `инлайн-код`, **жирный**, *курсив*.
 */
function mdToHtml(text) {
  const parts = [];
  const chunks = text.split(/(```[\s\S]*?(?:```|$))/g);
  for (const chunk of chunks) {
    if (chunk.startsWith("```")) {
      const m = chunk.match(/^```(\w*)\n?([\s\S]*?)(?:```|$)/);
      if (m) {
        const lang = m[1] ? ` data-lang="${esc(m[1])}"` : "";
        parts.push(`<pre${lang}>${esc(m[2].replace(/\n$/, ""))}</pre>`);
      }
    } else {
      let t = esc(chunk);
      t = t.replace(/\*\*([^*]+)\*\*/g, "<b>$1</b>");
      t = t.replace(/(^|\s)\*([^*\n]+)\*(?=\s|$|[.,!?])/g, "$1<i>$2</i>");
      t = t.replace(/`([^`\n]+)`/g, "<code>$1</code>");
      parts.push(t);
    }
  }
  return parts.join("");
}

/** Обрезка HTML-текста до лимита Telegram (4096), не ломая теги. */
function clampHtml(html, limit = 4000) {
  if (html.length <= limit) return html;
  // ищем границу, не разрывающую <pre>/<code>
  let cut = html.lastIndexOf("</pre>", limit);
  if (cut > 100) return html.slice(0, cut + 6);
  return html.slice(0, limit);
}

/* ───────────────── КОД → ФАЙЛЫ (html, python, c++) ───────────────── */

const CODE_EXT = { html: "html", htm: "html", python: "py", py: "py", cpp: "cpp", cplusplus: "cpp", "c++": "cpp", c: "c" };

/** Извлечение блоков ```lang ... ``` из обычного текста ответа. */
function extractCodeBlocks(text) {
  const blocks = [];
  const re = /```([\w+#.-]*)[^\S\n]*\r?\n([\s\S]*?)```/g;
  let m;
  while ((m = re.exec(text)) !== null) {
    blocks.push({ lang: (m[1] || "").toLowerCase(), code: m[2] });
  }
  return blocks;
}

function codeFileName(lang, index) {
  const suffix = index > 1 ? `_${index}` : "";
  if (lang === "html" || lang === "htm") return `index${suffix}.html`;
  if (lang === "python" || lang === "py") return `main${suffix}.py`;
  return `main${suffix}.cpp`;
}

/** Отправить кодовые блоки как файлы документов в чате (html / python / c++). */
async function sendCodeFiles(ctx, fullText) {
  let sent = 0;
  const counts = {};
  for (const block of extractCodeBlocks(fullText)) {
    const langKey = block.lang === "python3" ? "python" : block.lang;
    const ext = CODE_EXT[langKey];
    if (!ext) continue;
    counts[langKey] = (counts[langKey] || 0) + 1;
    const fileName = codeFileName(langKey, counts[langKey]);
    try {
      await ctx.replyWithDocument(
        new InputFile(Buffer.from(block.code, "utf8"), fileName),
        {
          caption: `📄 <b>Файл с кодом:</b> <code>${fileName}</code>`,
          parse_mode: "HTML",
        }
      );
      sent++;
    } catch (e) {
      console.error(`[${now()}] ⚠️ Не удалось отправить файл ${fileName}:`, e.message);
    }
  }
  return sent;
}

/* ────────────────── ЖИВОЙ РЕДАКТОР СТРИМА ────────────────── */

class LiveMessage {
  constructor(ctx, header) {
    this.ctx = ctx;
    this.header = header;   // 🎨 шапка сообщения
    this.text = "";
    this.msgId = null;
    this.lastEdit = 0;
    this.lastSent = "";
    this.overflow = false;  // превысили лимит — создаём продолжение
  }

  async init() {
    const msg = await this.ctx.reply(
      this.header + "\n<i>⏳ генерирую ответ…</i>",
      { parse_mode: "HTML" }
    );
    this.msgId = msg.message_id;
  }

  async push(chunk) {
    this.text += chunk;
    if (this.text.length > 3800) this.overflow = true;
    const nowMs = Date.now();
    if (nowMs - this.lastEdit >= CONFIG.editInterval && !this.overflow) {
      this.lastEdit = nowMs;
      await this.flush(true);
    }
  }

  /** Рендер текущего состояния: шапка + текст + статус */
  render(streaming) {
    const body = streaming ? this.text + " ▍" : this.text;
    const status = streaming ? "\n\n<i>⏳ печатает…</i>" : "";
    return this.header + "\n" + mdToHtml(body) + status;
  }

  async flush(streaming) {
    if (!this.msgId || this.overflow) return;
    const html = clampHtml(this.render(streaming));
    if (html === this.lastSent) return;
    try {
      await this.ctx.api.editMessageText(
        this.ctx.chat.id, this.msgId, html, { parse_mode: "HTML" }
      );
      this.lastSent = html;
    } catch (e) {
      if (!/not modified/i.test(String(e.message))) {
        console.error(`[${now()}] ⚠️ editMessageText:`, e.message);
      }
    }
  }

  /** Сообщение переполнилось — финализируем его и начинаем новое. */
  async split() {
    // Принудительно отправляем старое сообщение без статуса стриминга
    if (this.msgId) {
      try {
        await this.ctx.api.editMessageText(
          this.ctx.chat.id,
          this.msgId,
          clampHtml(this.render(false)),
          { parse_mode: "HTML" }
        );
      } catch (e) {}
    }
    const cont = new LiveMessage(this.ctx, "┊ <i>продолжение…</i>");
    // Переносим последние 400 символов старого текста вcontinuation, чтобы сохранить контекст
    cont.text = this.text.slice(-400);
    cont.overflow = false;
    cont.lastSent = "";
    await cont.init();
    return cont;
  }

  async finalize() {
    // Всегда принудительно отправляем финал, чтобы убрать курсор/статус
    if (this.msgId) {
      try {
        await this.ctx.api.editMessageText(
          this.ctx.chat.id,
          this.msgId,
          clampHtml(this.render(false)),
          { parse_mode: "HTML" }
        );
      } catch (e) {}
    }
  }
}

/* ─────────────────────── КОМАНДЫ ─────────────────────── */

bot.command("start", async (ctx) => {
  history.delete(ctx.chat.id);
  await ctx.reply(
    "🌟 <b>Astra AI</b> — твой умный собеседник в Telegram!\n\n" +
    "🧠 Модель: <code>gpt-6.2-sol</code>\n" +
    "⚡️ Стриминг ответов в реальном времени\n\n" +
    "<b>Команды:</b>\n" +
    "🔸 /help — справка\n" +
    "🔸 /settings — настройки\n" +
    "🔸 /reset — очистить диалог\n" +
    "🔸 /stats — статистика\n\n" +
    "💬 Просто напиши мне что-нибудь!",
    { parse_mode: "HTML" }
  );
});

bot.command("help", async (ctx) => {
  await ctx.reply(
    "📖 <b>Справка Astra AI</b>\n\n" +
    "• Я помню контекст диалога (кнопкой 🧹 можно сбросить)\n" +
    "• Отвечаю со стримингом — текст появляется живьём ✨\n" +
    "• Умею писать и объяснять код, переводить, креативить\n\n" +
    "<b>Команды:</b>\n" +
    "/start — приветствие\n" +
    "/settings — температура и память\n" +
    "/reset — новый диалог\n" +
    "/stats — инфо о чате",
    { parse_mode: "HTML" }
  );
});

bot.command("reset", async (ctx) => {
  history.delete(ctx.chat.id);
  await ctx.reply("🧹 <b>Память диалога очищена!</b>\nНачинаем с чистого листа ✨", {
    parse_mode: "HTML",
  });
});

bot.command("stats", async (ctx) => {
  const h = getHistory(ctx.chat.id);
  await ctx.reply(
    "📊 <b>Статистика</b>\n" +
    `🧠 Модель: <code>${MODEL}</code>\n` +
    `💬 Сообщений в памяти: <b>${h.length}</b>\n` +
    `🌡 Temperature: <code>${CONFIG.temperature}</code>\n` +
    `💾 Лимит памяти: <b>${CONFIG.historyLimit}</b> сообщений`,
    { parse_mode: "HTML" }
  );
});

bot.command("settings", async (ctx) => {
  await sendSettings(ctx);
});

async function sendSettings(ctx) {
  const kb = new InlineKeyboard()
    .text(`🌡 Креатив: ${CONFIG.temperature.toFixed(1)}`, "temp")
    .text(`💾 Память: ${CONFIG.historyLimit}`, "mem")
    .row()
    .text("🧹 Сбросить диалог", "reset")
    .text("🔄 Обновить", "settings");
  await ctx.reply("⚙️ <b>Настройки Astra AI</b>", {
    parse_mode: "HTML",
    reply_markup: kb,
  });
}

/* Колбэки кнопок */
bot.callbackQuery("settings", async (ctx) => {
  const kb = new InlineKeyboard()
    .text(`🌡 Креатив: ${CONFIG.temperature.toFixed(1)}`, "temp")
    .text(`💾 Память: ${CONFIG.historyLimit}`, "mem")
    .row()
    .text("🧹 Сбросить диалог", "reset")
    .text("🔄 Обновить", "settings");
  await ctx.editMessageText("⚙️ <b>Настройки Astra AI</b>", {
    parse_mode: "HTML",
    reply_markup: kb,
  });
});

bot.callbackQuery("temp", async (ctx) => {
  CONFIG.temperature = Math.round(((CONFIG.temperature + 0.2) % 2.1) * 10) / 10;
  await ctx.answerCallbackQuery({ text: `🌡 Temperature: ${CONFIG.temperature}` });
  await ctx.editMessageReplyMarkup({ reply_markup: settingsKb() });
});

bot.callbackQuery("mem", async (ctx) => {
  const opts = [10, 20, 40, 60];
  CONFIG.historyLimit = opts[(opts.indexOf(CONFIG.historyLimit) + 1) % opts.length];
  await ctx.answerCallbackQuery({ text: `💾 Память: ${CONFIG.historyLimit} сообщений` });
  await ctx.editMessageReplyMarkup({ reply_markup: settingsKb() });
});

bot.callbackQuery("reset", async (ctx) => {
  history.delete(ctx.chat.id);
  await ctx.answerCallbackQuery({ text: "🧹 Диалог сброшен!" });
  await ctx.editMessageText("🧹 <b>Память диалога очищена!</b>\nНачинаем с чистого листа ✨", {
    parse_mode: "HTML",
  });
});

function settingsKb() {
  return new InlineKeyboard()
    .text(`🌡 Креатив: ${CONFIG.temperature.toFixed(1)}`, "temp")
    .text(`💾 Память: ${CONFIG.historyLimit}`, "mem")
    .row()
    .text("🧹 Сбросить диалог", "reset")
    .text("🔄 Обновить", "settings");
}

/* ─────────────────── ГЛАВНЫЙ ОБРАБОТЧИК ─────────────────── */

const KNOWN_COMMANDS = new Set(["start", "help", "settings", "reset", "stats"]);

bot.on("message:text", async (ctx) => {
  const chatId = ctx.chat.id;
  const userText = ctx.message.text;

  if (userText.startsWith("/")) {
    const cmd = userText.split(/\s+/)[0].slice(1).toLowerCase();
    if (KNOWN_COMMANDS.has(cmd)) {
      // Команда уже обработана через bot.command
      return;
    }
    await ctx.reply("🤔 Неизвестная команда. /help — список команд.");
    return;
  }

  console.log(`[${now()}] 💬 ${ctx.from?.username || ctx.from?.first_name}: ${userText.slice(0, 80)}`);

  const startMs = Date.now();
  const sendTyping = () => ctx.api.sendChatAction(ctx.chat.id, "typing").catch(() => {});
  await sendTyping();

  let live = new LiveMessage(
    ctx,
    `🌟 <b>Astra</b> ─ <i>${MODEL}</i>`
  );
  await live.init().catch(() => {});

  pushHistory(chatId, "user", userText);

  // Периодический typing, пока стрим идёт
  let typingAlive = true;
  const typingLoop = (async () => {
    while (typingAlive) {
      await sendTyping();
      await sleep(4500);
    }
  })();

  let full = "";
  try {
    const messages = [
      { role: "system", content: SYSTEM_PROMPT },
      ...getHistory(chatId),
    ];

    const stream = await openai.chat.completions.create({
      model: MODEL,
      messages,
      temperature: CONFIG.temperature,
      stream: true,
    });

    for await (const chunk of stream) {
      const delta = chunk.choices?.[0]?.delta?.content || "";
      if (!delta) continue;
      full += delta;
      if (live.overflow) {
        // Сообщение переполнилось: финализируем его и продолжаем новым
        live = await live.split();
      }
      await live.push(delta);
    }

    typingAlive = false;
    await live.finalize();
    if (full.trim().length === 0) {
      await ctx.api.editMessageText(
        ctx.chat.id, live.msgId,
        "🫥 Модель вернула пустой ответ. Попробуй ещё раз!",
        { parse_mode: "HTML" }
      );
    }
  } catch (err) {
    typingAlive = false;
    console.error(`[${now()}] ❌ Ошибка API:`, err.message);
    const errText =
      "⚠️ <b>Ошибка генерации</b>\n<code>" +
      esc(String(err.message || err).slice(0, 300)) +
      "</code>";
    try {
      await ctx.api.editMessageText(ctx.chat.id, live.msgId, errText, {
        parse_mode: "HTML",
      });
    } catch {
      await ctx.reply(errText, { parse_mode: "HTML" });
    }
  } finally {
    typingAlive = false;
    void typingLoop;
  }

  if (full.trim()) {
    pushHistory(chatId, "assistant", full);
    const sec = ((Date.now() - startMs) / 1000).toFixed(1);
    console.log(`[${now()}] ✅ Ответ готов за ${sec}с (${full.length} символов)`);

    // Извлекаем markdown-кодовые блоки и отправляем их файлами (html/python/c++)
    const filesSent = await sendCodeFiles(ctx, full);
    if (filesSent > 0) {
      console.log(`[${now()}] 📄 Отправлено файлов с кодом: ${filesSent}`);
    }
  }
});

/* ───────────────────────── СТАРТ ───────────────────────── */

// Глобальный обработчик ошибок — бот не падает целиком
bot.catch((err) => {
  console.error(`[${now()}] ⚠️ Ошибка обработки:`, err.error ?? err);
});

bot.api.getMe().then((me) => {
  console.log("╔══════════════════════════════════════╗");
  console.log("║   🤖 RUBK AI BOT ЗАПУЩЕН!            ║");
  console.log(`║   👤 @{${me.username}}`.padEnd(39) + "║");
  console.log(`║   🧠 ${MODEL}`.padEnd(39) + "║");
  console.log("╚══════════════════════════════════════╝");
});

bot.start({
  onStart: () => console.log(`[${now()}] 🚀 Бот готов принимать сообщения!`),
  dropPendingUpdates: true,  // Не обрабатывать старые сообщения, если бот был выключен
});

// Грациозное завершение
process.on("SIGINT", () => {
  console.log("\n👋 Останавливаю бота…");
  bot.stop();
  process.exit(0);
});
