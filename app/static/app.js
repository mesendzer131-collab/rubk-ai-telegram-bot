/* ═══════════════════════════════════════════════════════════
   Astra AI — клиент веб-версии и Telegram Mini App
   ═══════════════════════════════════════════════════════════ */
(() => {
  'use strict';

  const $ = (sel, root = document) => root.querySelector(sel);
  const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));

  const LS_TOKEN = 'astra_token';
  const MAX_FILES = 10;
  const MAX_FILE_SIZE = 5 * 1024 * 1024;

  const TEXT_EXTS = new Set(('py pyw pyi txt text md markdown rst html htm xhtml css scss sass less js mjs cjs jsx ts tsx vue svelte ' +
    'json jsonc json5 xml svg yaml yml toml ini cfg conf env properties csv tsv sql graphql gql proto ' +
    'sh bash zsh fish bat cmd ps1 psm1 c h cpp cc cxx hpp hh cs java kt kts scala go rs swift dart php rb lua pl r m mm ' +
    'dockerfile makefile cmake gitignore editorconfig log tex srt vtt asm s groovy gradle').split(' '));
  const IMAGE_EXTS = new Set(['png', 'jpg', 'jpeg', 'webp', 'gif', 'bmp']);
  const ALLOWED_ACCEPT = Array.from(TEXT_EXTS).concat(Array.from(IMAGE_EXTS)).map(e => '.' + e).join(',');

  const tg = (window.Telegram && window.Telegram.WebApp) ? window.Telegram.WebApp : null;

  const state = {
    token: localStorage.getItem(LS_TOKEN) || '',
    user: null,
    stats: null,
    model: '',
    chats: [],
    currentChatId: null,
    currentChat: null,
    messages: [],
    prompts: [],
    promptFilter: 'all',
    promptQuery: '',
    pendingFiles: [],
    streaming: false,
    booting: true,
    view: 'chat',
    authMode: 'login',
    promptModalMode: 'add',
    editingPromptId: null,
  };

  /* ───────────────────────── Утилиты ───────────────────────── */

  function escapeHtml(s) {
    return String(s ?? '')
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;');
  }
  function escapeAttr(s) {
    return escapeHtml(s).replace(/"/g, '&quot;').replace(/'/g, '&#39;');
  }
  function extOf(name) {
    const base = String(name || '').split(/[\\/]/).pop();
    const lower = base.toLowerCase();
    if (['dockerfile', 'makefile', '.gitignore', '.env', '.editorconfig'].includes(lower)) return lower.replace(/^\./, '');
    const idx = base.lastIndexOf('.');
    if (idx > 0 || (idx === 0 && base.indexOf('.', 1) > 0)) return base.slice(idx + 1).toLowerCase();
    return '';
  }
  function isAllowedFile(name) {
    const ext = extOf(name);
    return TEXT_EXTS.has(ext) || IMAGE_EXTS.has(ext);
  }
  function kindForExt(ext) { return IMAGE_EXTS.has(ext) ? 'image' : 'text'; }
  function iconForFile(f) {
    const ext = String(f.ext || extOf(f.name || '')).toLowerCase();
    if (f.kind === 'image' || IMAGE_EXTS.has(ext)) return '🖼';
    if (ext === 'py') return '🐍';
    if (['html', 'htm', 'css', 'scss', 'sass', 'less', 'vue', 'svelte'].includes(ext)) return '🎨';
    if (['js', 'mjs', 'cjs', 'jsx', 'ts', 'tsx'].includes(ext)) return '⚡';
    if (['json', 'yaml', 'yml', 'toml', 'xml', 'ini', 'cfg', 'env'].includes(ext)) return '⚙️';
    if (['md', 'txt', 'text', 'rst'].includes(ext)) return '📝';
    if (['sql'].includes(ext)) return '🗄';
    return '📄';
  }
  function humanSize(n) {
    n = Number(n) || 0;
    if (n < 1024) return n + ' Б';
    if (n < 1048576) return (n / 1024).toFixed(1) + ' КБ';
    return (n / 1048576).toFixed(2) + ' МБ';
  }
  function formatTime(iso) {
    if (!iso) return '';
    try {
      const d = new Date(iso);
      if (isNaN(d.getTime())) return '';
      return d.toLocaleTimeString('ru-RU', { hour: '2-digit', minute: '2-digit' });
    } catch (e) { return ''; }
  }
  function dot() {
    const s = document.createElement('span');
    s.className = 'meta-dot';
    s.textContent = '·';
    return s;
  }
  function h(tag, className, text) {
    const el = document.createElement(tag);
    if (className) el.className = className;
    if (text !== undefined && text !== null) el.textContent = text;
    return el;
  }

  function toast(message, type = 'info', ms = 3200) {
    const root = $('#toast-root');
    const el = document.createElement('div');
    el.className = 'toast ' + (type === 'success' ? 'success' : type === 'error' ? 'error' : '');
    const icon = type === 'success' ? '✅' : type === 'error' ? '⚠️' : '✨';
    const ic = document.createElement('span'); ic.textContent = icon;
    const txt = document.createElement('span'); txt.textContent = message;
    el.append(ic, txt);
    root.appendChild(el);
    setTimeout(() => {
      el.classList.add('out');
      setTimeout(() => el.remove(), 260);
    }, ms);
  }

  async function copyText(text) {
    try {
      await navigator.clipboard.writeText(text);
      return true;
    } catch (e) {
      try {
        const ta = document.createElement('textarea');
        ta.value = text;
        ta.style.position = 'fixed';
        ta.style.left = '-9999px';
        document.body.appendChild(ta);
        ta.select();
        const ok = document.execCommand('copy');
        ta.remove();
        return ok;
      } catch (e2) { return false; }
    }
  }

  function downloadText(filename, text) {
    try {
      const blob = new Blob([text], { type: 'text/plain;charset=utf-8' });
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = filename;
      document.body.appendChild(a);
      a.click();
      a.remove();
      setTimeout(() => URL.revokeObjectURL(url), 1500);
    } catch (e) { toast('Не удалось скачать файл', 'error'); }
  }

  /* ───────────────────────── Подсветка кода ───────────────────────── */

  const HL_KEYWORDS = {
    python: 'and|as|assert|async|await|break|class|continue|def|del|elif|else|except|finally|for|from|global|if|import|in|is|lambda|nonlocal|not|or|pass|raise|return|try|while|with|yield|True|False|None|match|case|self|cls',
    js: 'async|await|break|case|catch|class|const|continue|debugger|default|delete|do|else|export|extends|finally|for|from|function|if|import|in|instanceof|let|new|of|return|static|super|switch|this|throw|try|typeof|var|void|while|with|yield|true|false|null|undefined|interface|type|enum|implements|public|private|protected|readonly|declare|namespace',
    clike: 'auto|break|case|char|class|const|continue|default|do|double|else|enum|extern|float|for|friend|goto|if|inline|int|long|namespace|new|operator|private|protected|public|register|return|short|signed|sizeof|static|struct|switch|template|this|throw|try|catch|typedef|typename|union|unsigned|using|virtual|void|volatile|while|bool|true|false|null|var|let|func|function|package|import|go|defer|chan|map|range|select|type|interface|fn|mut|impl|trait|pub|use|match|enum|mod|crate|val|object|override|fun|when|data|sealed|suspend|echo|array|dict|list|str|print|require|include|extends|implements|final|abstract|synchronized|boolean|byte|throws|async|await|String|Vec|Option|Result',
    sql: 'SELECT|FROM|WHERE|INSERT|INTO|VALUES|UPDATE|SET|DELETE|CREATE|TABLE|ALTER|DROP|INDEX|JOIN|LEFT|RIGHT|INNER|OUTER|ON|AS|AND|OR|NOT|NULL|IS|IN|LIKE|ORDER|BY|GROUP|HAVING|LIMIT|OFFSET|DISTINCT|UNION|ALL|PRIMARY|KEY|FOREIGN|REFERENCES|DEFAULT|COUNT|SUM|AVG|MIN|MAX|CASE|WHEN|THEN|ELSE|END|ASC|DESC|IF|EXISTS',
    json: 'true|false|null',
  };

  function langFamily(lang) {
    const l = String(lang || '').trim().toLowerCase();
    if (['py', 'python', 'python3'].includes(l)) return 'python';
    if (['js', 'javascript', 'jsx', 'ts', 'typescript', 'tsx', 'mjs', 'cjs'].includes(l)) return 'js';
    if (['html', 'htm', 'xml', 'svg', 'vue', 'svelte', 'xhtml'].includes(l)) return 'markup';
    if (['css', 'scss', 'sass', 'less'].includes(l)) return 'css';
    if (l === 'json' || l === 'jsonc') return 'json';
    if (l === 'sql') return 'sql';
    if (['bash', 'sh', 'zsh', 'shell', 'powershell', 'ps1', 'c', 'h', 'cpp', 'cc', 'cxx', 'hpp', 'cs', 'csharp', 'java', 'go', 'golang', 'rust', 'rs', 'kotlin', 'kt', 'swift', 'dart', 'php', 'rb', 'ruby', 'lua', 'r', 'scala', 'groovy', 'yaml', 'yml', 'toml', 'ini', 'dockerfile', 'makefile'].includes(l)) return 'clike';
    return '';
  }

  function highlightByGroups(code, re, map) {
    let out = '';
    let last = 0;
    let m;
    re.lastIndex = 0;
    while ((m = re.exec(code)) !== null) {
      if (m.index > last) out += escapeHtml(code.slice(last, m.index));
      const groups = m.groups || {};
      let cls = 'str';
      for (const key of Object.keys(groups)) {
        if (groups[key] !== undefined) { cls = map[key] || key; break; }
      }
      out += '<span class="tok-' + cls + '">' + escapeHtml(m[0]) + '</span>';
      last = m.index + m[0].length;
      if (m[0].length === 0) re.lastIndex++;
    }
    out += escapeHtml(code.slice(last));
    return out;
  }

  function highlightMarkup(code) {
    const re = /(?<com><!--[\s\S]*?-->)|(?<tag><\/?[A-Za-z][^>]*>)|(?<entity>&[a-zA-Z#0-9]+;)/g;
    let out = '';
    let last = 0;
    let m;
    while ((m = re.exec(code)) !== null) {
      if (m.index > last) out += escapeHtml(code.slice(last, m.index));
      if (m.groups.com !== undefined) {
        out += '<span class="tok-com">' + escapeHtml(m.groups.com) + '</span>';
      } else if (m.groups.tag !== undefined) {
        const tag = m.groups.tag;
        const tm = /^(<\/?)([A-Za-z][\w:-]*)([\s\S]*?)(\/?>)$/.exec(tag);
        if (tm) {
          const attrs = escapeHtml(tm[3]).replace(/([A-Za-z_:][\w:.-]*)(=)("[^"]*"|'[^']*')/g, '<span class="tok-attr">$1</span>$2<span class="tok-str">$3</span>');
          out += '<span class="tok-tag">' + escapeHtml(tm[1] + tm[2]) + '</span>' + attrs + '<span class="tok-tag">' + escapeHtml(tm[4]) + '</span>';
        } else {
          out += '<span class="tok-tag">' + escapeHtml(tag) + '</span>';
        }
      } else {
        out += '<span class="tok-key2">' + escapeHtml(m[0]) + '</span>';
      }
      last = m.index + m[0].length;
    }
    out += escapeHtml(code.slice(last));
    return out;
  }

  const CSS_HL_RE = /(?<com>\/\*[\s\S]*?\*\/)|(?<str>"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*')|(?<key>[A-Za-z-]+)(?=\s*:)|(?<num>-?\d+(?:\.\d+)?(?:px|em|rem|%|vh|vw|s|ms|deg|fr)?)/g;

  function highlightCode(code, lang) {
    const fam = langFamily(lang);
    if (!fam) return escapeHtml(code);
    try {
      if (fam === 'markup') return highlightMarkup(code);
      if (fam === 'css') return highlightByGroups(code, CSS_HL_RE, { com: 'com', str: 'str', key: 'key', num: 'num' });
      const parts = [];
      if (fam === 'python') {
        parts.push('(?<com>#[^\\n]*)');
        parts.push('(?<str>"""[\\s\\S]*?"""|\'\'\'[\\s\\S]*?\'\'\'|"(?:\\\\.|[^"\\\\\\n])*"|\'(?:\\\\.|[^\'\\\\\\n])*\')');
      } else if (fam === 'sql') {
        parts.push('(?<com>--[^\\n]*|\\/\\*[\\s\\S]*?\\*\\/)');
        parts.push('(?<str>\'(?:\'\'|[^\'])*\'|"(?:""|[^"])*")');
      } else if (fam === 'json') {
        parts.push('(?<key>"(?:\\\\.|[^"\\\\])*"(?=\\s*:))');
        parts.push('(?<str>"(?:\\\\.|[^"\\\\])*")');
      } else {
        parts.push('(?<com>\\/\\/[^\\n]*|\\/\\*[\\s\\S]*?\\*\\/)');
        parts.push('(?<str>`(?:\\\\.|[^`\\\\])*`|"(?:\\\\.|[^"\\\\\\n])*"|\'(?:\\\\.|[^\'\\\\\\n])*\')');
      }
      parts.push('(?<num>\\b\\d+(?:\\.\\d+)?\\b)');
      const kw = HL_KEYWORDS[fam];
      if (kw) parts.push('(?<key>\\b(?:' + kw + ')\\b)');
      if (fam !== 'json') parts.push('(?<fn>\\b[A-Za-z_]\\w*(?=\\s*\\())');
      const re = new RegExp(parts.join('|'), 'g');
      return highlightByGroups(code, re, { com: 'com', str: 'str', key: 'key', num: 'num', fn: 'fn' });
    } catch (e) {
      return escapeHtml(code);
    }
  }

  const LANG_FILES = {
    python: ['main.py', 'py'], py: ['main.py', 'py'], python3: ['main.py', 'py'],
    html: ['index.html', 'html'], htm: ['index.html', 'html'], xhtml: ['index.html', 'html'],
    css: ['style.css', 'css'], scss: ['style.scss', 'scss'], sass: ['style.scss', 'scss'], less: ['style.less', 'less'],
    javascript: ['script.js', 'js'], js: ['script.js', 'js'], mjs: ['script.mjs', 'mjs'], cjs: ['script.cjs', 'cjs'],
    jsx: ['App.jsx', 'jsx'], react: ['App.jsx', 'jsx'], typescript: ['main.ts', 'ts'], ts: ['main.ts', 'ts'], tsx: ['App.tsx', 'tsx'],
    json: ['data.json', 'json'], jsonc: ['data.jsonc', 'jsonc'], xml: ['file.xml', 'xml'], svg: ['image.svg', 'svg'],
    yaml: ['config.yaml', 'yaml'], yml: ['config.yaml', 'yaml'], toml: ['config.toml', 'toml'], ini: ['config.ini', 'ini'], cfg: ['config.cfg', 'cfg'],
    markdown: ['README.md', 'md'], md: ['README.md', 'md'], text: ['file.txt', 'txt'], txt: ['file.txt', 'txt'], plaintext: ['file.txt', 'txt'], csv: ['data.csv', 'csv'],
    bash: ['script.sh', 'sh'], sh: ['script.sh', 'sh'], shell: ['script.sh', 'sh'], zsh: ['script.sh', 'sh'],
    powershell: ['script.ps1', 'ps1'], ps1: ['script.ps1', 'ps1'], bat: ['script.bat', 'bat'], batch: ['script.bat', 'bat'], cmd: ['script.bat', 'bat'],
    c: ['main.c', 'c'], h: ['main.h', 'h'], cpp: ['main.cpp', 'cpp'], 'c++': ['main.cpp', 'cpp'], cplusplus: ['main.cpp', 'cpp'], hpp: ['main.hpp', 'hpp'],
    csharp: ['Program.cs', 'cs'], cs: ['Program.cs', 'cs'], 'c#': ['Program.cs', 'cs'], java: ['Main.java', 'java'], kotlin: ['Main.kt', 'kt'], kt: ['Main.kt', 'kt'],
    go: ['main.go', 'go'], golang: ['main.go', 'go'], rust: ['main.rs', 'rs'], rs: ['main.rs', 'rs'], php: ['index.php', 'php'],
    ruby: ['main.rb', 'rb'], rb: ['main.rb', 'rb'], swift: ['main.swift', 'swift'], dart: ['main.dart', 'dart'], lua: ['main.lua', 'lua'],
    sql: ['query.sql', 'sql'], vue: ['App.vue', 'vue'], svelte: ['App.svelte', 'svelte'], dockerfile: ['Dockerfile', 'dockerfile'],
  };
  function suggestFilename(lang) {
    const mapped = LANG_FILES[String(lang || '').toLowerCase()];
    if (mapped) return mapped[0];
    const safe = String(lang || 'txt').replace(/[^a-z0-9+#-]/gi, '').slice(0, 12) || 'txt';
    return 'code.' + safe;
  }

  /* ───────────────────────── Markdown → HTML (безопасно) ───────────────────────── */

  function renderInline(raw) {
    let s = escapeHtml(raw);
    const stash = [];
    s = s.replace(/`([^`\n]+)`/g, (m, code) => {
      stash.push('<code>' + code + '</code>');
      return '\u0000' + (stash.length - 1) + '\u0001';
    });
    s = s.replace(/\[([^\]\n]+)\]\((https?:\/\/[^\s)]+)\)/g, '<a href="$2" target="_blank" rel="noopener noreferrer">$1</a>');
    s = s.replace(/\*\*([^*\n]+?)\*\*/g, '<strong>$1</strong>');
    s = s.replace(/__([^_\n]+?)__/g, '<strong>$1</strong>');
    s = s.replace(/~~([^~\n]+?)~~/g, '<del>$1</del>');
    s = s.replace(/\|\|([^|\n]+?)\|\|/g, '<span class="spoiler">$1</span>');
    s = s.replace(/(^|[^\w*])\*(?!\s)([^*\n]+?)(?<!\s)\*(?![\w*])/g, '$1<em>$2</em>');
    s = s.replace(/\u0000(\d+)\u0001/g, (m, i) => stash[Number(i)]);
    return s;
  }

  function codeBlockHtml(lang, code) {
    const label = lang || 'code';
    return (
      '<div class="code-block">' +
        '<div class="code-head">' +
          '<span class="code-lang"><i></i>' + escapeHtml(label) + '</span>' +
          '<div class="code-actions">' +
            '<button type="button" class="code-btn" data-action="copy">Копировать</button>' +
            '<button type="button" class="code-btn" data-action="download">Скачать</button>' +
          '</div>' +
        '</div>' +
        '<pre><code>' + highlightCode(code, lang) + '</code></pre>' +
        '<textarea class="code-raw" hidden>' + escapeHtml(code) + '</textarea>' +
      '</div>'
    );
  }

  function renderMarkdown(md) {
    const text = String(md || '').replace(/\r\n/g, '\n');
    const lines = text.split('\n');
    let html = '';
    let para = [];
    let i = 0;

    const flushPara = () => {
      if (para.length) {
        html += '<p>' + para.map(renderInline).join('<br>') + '</p>';
        para = [];
      }
    };

    while (i < lines.length) {
      const line = lines[i];

      const fence = /^```\s*([\w+#.\-]*)\s*$/.exec(line);
      if (fence) {
        flushPara();
        const lang = fence[1] || '';
        const codeLines = [];
        i++;
        while (i < lines.length && !/^```\s*$/.test(lines[i])) {
          codeLines.push(lines[i]);
          i++;
        }
        if (i < lines.length) i++;
        html += codeBlockHtml(lang, codeLines.join('\n'));
        continue;
      }

      const heading = /^(#{1,6})\s+(.*)$/.exec(line);
      if (heading) {
        flushPara();
        const lvl = Math.min(heading[1].length + 1, 5);
        html += '<h' + lvl + '>' + renderInline(heading[2]) + '</h' + lvl + '>';
        i++;
        continue;
      }

      if (/^\s*([-*_])(?:\s*\1){2,}\s*$/.test(line)) {
        flushPara();
        html += '<hr>';
        i++;
        continue;
      }

      if (/^\s*>\s?/.test(line)) {
        flushPara();
        const quote = [];
        while (i < lines.length && /^\s*>\s?/.test(lines[i])) {
          quote.push(lines[i].replace(/^\s*>\s?/, ''));
          i++;
        }
        html += '<blockquote>' + renderMarkdown(quote.join('\n')) + '</blockquote>';
        continue;
      }

      if (/^\s*[-*+]\s+/.test(line) || /^\s*\d+[.)]\s+/.test(line)) {
        flushPara();
        const ordered = /^\s*\d+[.)]\s+/.test(line);
        const items = [];
        while (i < lines.length && (/^\s*[-*+]\s+/.test(lines[i]) || /^\s*\d+[.)]\s+/.test(lines[i]))) {
          items.push(lines[i].replace(/^\s*(?:[-*+]|\d+[.)])\s+/, ''));
          i++;
        }
        const tag = ordered ? 'ol' : 'ul';
        html += '<' + tag + '>' + items.map(it => '<li>' + renderInline(it) + '</li>').join('') + '</' + tag + '>';
        continue;
      }

      if (!line.trim()) {
        flushPara();
        i++;
        continue;
      }

      para.push(line);
      i++;
    }
    flushPara();
    return html;
  }

  /* ───────────────────────── API ───────────────────────── */

  class ApiError extends Error {
    constructor(message, status) {
      super(message);
      this.status = status;
    }
  }

  function clearSession() {
    state.token = '';
    state.user = null;
    state.stats = null;
    state.currentChatId = null;
    state.currentChat = null;
    state.messages = [];
    state.chats = [];
    state.prompts = [];
    state.pendingFiles = [];
    localStorage.removeItem(LS_TOKEN);
  }

  function onUnauthorized() {
    clearSession();
    hideBoot();
    showAuth('Сессия истекла — войди снова.');
  }

  async function api(path, opts = {}) {
    const { method = 'GET', body, formData, auth = true } = opts;
    const headers = {};
    if (auth && state.token) headers['Authorization'] = 'Bearer ' + state.token;
    let payload;
    if (formData) {
      payload = formData;
    } else if (body !== undefined) {
      headers['Content-Type'] = 'application/json';
      payload = JSON.stringify(body);
    }
    let res;
    try {
      res = await fetch(path, { method, headers, body: payload });
    } catch (e) {
      throw new ApiError('Нет соединения с сервером. Проверь, что он запущен.', 0);
    }
    let data = null;
    const ct = res.headers.get('content-type') || '';
    if (ct.includes('application/json')) {
      try { data = await res.json(); } catch (e) { data = null; }
    }
    if (!res.ok) {
      let msg = 'Ошибка запроса';
      if (data && data.detail) {
        if (typeof data.detail === 'string') msg = data.detail;
        else if (Array.isArray(data.detail)) msg = 'Проверь введённые данные';
        else msg = String(data.detail);
      } else if (res.status === 413) {
        msg = 'Файл слишком большой';
      }
      if (res.status === 401 && auth && state.token && !state.booting) onUnauthorized();
      throw new ApiError(msg, res.status);
    }
    return data;
  }

  function applySession(data) {
    state.token = data.token;
    localStorage.setItem(LS_TOKEN, data.token);
    state.user = data.user;
    state.stats = data.stats || null;
    state.model = data.model || state.model;
  }

  /* ───────────────────────── Загрузка / авторизация ───────────────────────── */

  function hideBoot() {
    state.booting = false;
    const b = $('#boot-loader');
    if (b) b.classList.add('done');
  }

  function setupTelegram() {
    if (!tg) return;
    try {
      tg.ready();
      tg.expand();
      if (tg.setHeaderColor) tg.setHeaderColor('#070912');
      if (tg.setBackgroundColor) tg.setBackgroundColor('#070912');
    } catch (e) { /* ignore */ }
  }

  function setAuthMode(mode) {
    state.authMode = mode;
    $$('.auth-tab').forEach(t => t.classList.toggle('active', t.dataset.mode === mode));
    $('#auth-display-wrap').classList.toggle('hidden', mode !== 'register');
    $('#auth-password').setAttribute('autocomplete', mode === 'register' ? 'new-password' : 'current-password');
    $('#auth-submit').textContent = mode === 'register' ? 'Создать аккаунт' : 'Войти';
    hideAuthError();
  }

  function showAuthError(msg) {
    const el = $('#auth-error');
    el.textContent = msg;
    el.classList.remove('hidden');
  }
  function hideAuthError() { $('#auth-error').classList.add('hidden'); }

  function showAuth(message) {
    $('#main-screen').classList.add('hidden');
    $('#auth-screen').classList.remove('hidden');
    closeModal();
    closeSidebar();
    setAuthMode(state.authMode);
    if (message) showAuthError(message);
    setTimeout(() => {
      const target = state.authMode === 'register' ? $('#auth-username') : $('#auth-username');
      if (target) target.focus();
    }, 80);
  }

  async function onAuthSubmit(ev) {
    ev.preventDefault();
    hideAuthError();
    const username = $('#auth-username').value.trim();
    const password = $('#auth-password').value;
    const displayName = $('#auth-display').value.trim();
    if (username.length < 3) return showAuthError('Ник должен быть не короче 3 символов');
    if (password.length < 6) return showAuthError('Пароль должен быть не короче 6 символов');
    const btn = $('#auth-submit');
    btn.disabled = true;
    btn.textContent = state.authMode === 'register' ? 'Создаю аккаунт…' : 'Вхожу…';
    try {
      const body = state.authMode === 'register'
        ? { username, password, display_name: displayName }
        : { username, password };
      const data = await api(state.authMode === 'register' ? '/api/register' : '/api/login', { method: 'POST', body, auth: false });
      applySession(data);
      $('#auth-password').value = '';
      await enterApp();
    } catch (e) {
      showAuthError(e.message || 'Не получилось войти');
    } finally {
      btn.disabled = false;
      btn.textContent = state.authMode === 'register' ? 'Создать аккаунт' : 'Войти';
    }
  }

  async function logout() {
    try { await api('/api/logout', { method: 'POST' }); } catch (e) { /* ignore */ }
    clearSession();
    closeModal();
    showAuth();
    toast('Ты вышел из аккаунта');
  }

  /* ───────────────────────── Каркас приложения ───────────────────────── */

  function renderUserCard() {
    const u = state.user;
    if (!u) return;
    const name = u.display_name || u.username;
    $('#user-name').textContent = name;
    $('#user-username').textContent = '@' + u.username;
    $('#user-avatar').textContent = String(name).trim().charAt(0).toUpperCase() || 'A';
    $('#model-name').textContent = state.model || 'AI';
  }

  async function enterApp() {
    if (!state.user) return;
    $('#auth-screen').classList.add('hidden');
    $('#main-screen').classList.remove('hidden');
    renderUserCard();
    closeSidebar();
    state.currentChatId = null;
    state.currentChat = null;
    state.messages = [];
    state.pendingFiles = [];
    state.streaming = false;
    switchView('chat');
    renderHeader();
    renderPromptBanner();
    renderFileChips();
    renderMessages();
    updateComposerState();
    try {
      await Promise.all([loadChats(), loadPrompts()]);
      if (state.chats.length) {
        await openChat(state.chats[0].id, true);
      } else {
        renderChatList();
        renderHeader();
        renderMessages();
      }
    } catch (e) {
      if (e.status !== 401) toast(e.message || 'Не удалось загрузить данные', 'error');
    }
  }

  function openSidebar() {
    $('#sidebar').classList.add('open');
    $('#sidebar-overlay').classList.add('show');
  }
  function closeSidebar() {
    $('#sidebar').classList.remove('open');
    $('#sidebar-overlay').classList.remove('show');
  }

  function switchView(view) {
    state.view = view;
    $('#view-chat').classList.toggle('hidden', view !== 'chat');
    $('#view-prompts').classList.toggle('hidden', view !== 'prompts');
    $$('.nav-item').forEach(b => b.classList.toggle('active', b.dataset.view === view));
    if (view === 'prompts') {
      renderPromptsFilters();
      renderPrompts();
      loadPrompts().catch(() => {});
    }
  }

  function renderHeader() {
    $('#chat-title').textContent = (state.currentChat && state.currentChat.title) || 'Новый чат';
    const count = state.currentChat ? Number(state.currentChat.message_count || 0) : 0;
    $('#chat-subtitle').textContent = count > 0
      ? (count + ' ' + plural(count, ['сообщение', 'сообщения', 'сообщений']) + ' в чате')
      : 'Astra AI · умный ИИ-ассистент';
  }

  function plural(n, forms) {
    const n10 = n % 10, n100 = n % 100;
    if (n10 === 1 && n100 !== 11) return forms[0];
    if (n10 >= 2 && n10 <= 4 && (n100 < 10 || n100 >= 20)) return forms[1];
    return forms[2];
  }

  function renderPromptBanner() {
    const banner = $('#prompt-banner');
    const chat = state.currentChat;
    if (chat && chat.prompt_id) {
      $('#prompt-banner-text').textContent = 'Активный промпт: «' + (chat.prompt_title || ('Промпт #' + chat.prompt_id)) + '»';
      banner.classList.remove('hidden');
    } else {
      banner.classList.add('hidden');
    }
  }

  async function clearActivePrompt() {
    if (!state.currentChatId || !state.currentChat || !state.currentChat.prompt_id) return;
    try {
      const data = await api('/api/chats/' + state.currentChatId, { method: 'PATCH', body: { prompt_id: null } });
      state.currentChat = data.chat;
      renderPromptBanner();
      renderHeader();
      await loadChats();
      toast('Промпт отключён');
    } catch (e) { toast(e.message, 'error'); }
  }

  /* ───────────────────────── Чаты ───────────────────────── */

  async function loadChats() {
    const data = await api('/api/chats');
    state.chats = data.chats || [];
    renderChatList();
  }

  function renderChatList() {
    const list = $('#chat-list');
    list.innerHTML = '';
    if (!state.chats.length) {
      list.appendChild(h('div', 'chat-list-empty', 'Пока нет чатов. Напиши первое сообщение — и он появится здесь ✨'));
      return;
    }
    for (const chat of state.chats) {
      const item = h('div', 'chat-item' + (chat.id === state.currentChatId ? ' active' : ''));
      item.dataset.id = chat.id;
      const main = h('div', 'chat-item-main');
      const title = h('span', 'chat-item-title', chat.title || 'Новый чат');
      title.title = chat.title || '';
      const sub = h('span', 'chat-item-sub');
      const parts = [];
      if (chat.prompt_title) parts.push('✨ ' + chat.prompt_title);
      parts.push((chat.message_count || 0) + ' ' + plural(chat.message_count || 0, ['сообщение', 'сообщения', 'сообщений']));
      sub.textContent = parts.join(' · ');
      main.append(title, sub);
      const del = h('button', 'chat-item-del', '🗑');
      del.type = 'button';
      del.title = 'Удалить чат';
      del.addEventListener('click', (e) => {
        e.stopPropagation();
        confirmDeleteChat(chat);
      });
      item.append(main, del);
      item.addEventListener('click', () => openChat(chat.id));
      list.appendChild(item);
    }
  }

  function confirmDeleteChat(chat) {
    if (state.streaming && chat.id === state.currentChatId) {
      toast('Дождись окончания ответа, затем удаляй чат', 'error');
      return;
    }
    confirmDialog({
      title: 'Удалить чат?',
      text: 'Чат «' + (chat.title || 'Новый чат') + '» и вся его история будут удалены навсегда.',
      confirmText: 'Удалить',
      danger: true,
      onConfirm: async () => {
        await api('/api/chats/' + chat.id, { method: 'DELETE' });
        if (chat.id === state.currentChatId) {
          state.currentChatId = null;
          state.currentChat = null;
          state.messages = [];
          renderHeader();
          renderPromptBanner();
          renderMessages();
        }
        await loadChats();
        toast('Чат удалён');
      },
    });
  }

  async function openChat(id, silent = false) {
    if (state.streaming) {
      if (!silent) toast('Дождись окончания ответа');
      return;
    }
    closeSidebar();
    switchView('chat');
    try {
      const data = await api('/api/chats/' + id + '/messages');
      state.currentChatId = data.chat.id;
      state.currentChat = data.chat;
      state.messages = data.messages || [];
      renderHeader();
      renderPromptBanner();
      renderMessages();
      renderChatList();
      scrollToBottom(true);
    } catch (e) {
      if (!silent && e.status !== 401) toast(e.message, 'error');
    }
  }

  async function startNewChat() {
    if (state.streaming) { toast('Дождись окончания ответа'); return; }
    closeSidebar();
    switchView('chat');
    state.currentChatId = null;
    state.currentChat = null;
    state.messages = [];
    state.pendingFiles = [];
    renderFileChips();
    renderHeader();
    renderPromptBanner();
    renderMessages();
    renderChatList();
    setTimeout(() => $('#message-input') && $('#message-input').focus(), 60);
  }

  /* ───────────────────────── Сообщения и стриминг ───────────────────────── */

  function scrollToBottom(force = false) {
    const sc = $('#chat-scroll');
    if (!sc) return;
    const near = sc.scrollHeight - sc.scrollTop - sc.clientHeight < 180;
    if (force || near) sc.scrollTop = sc.scrollHeight;
  }

  function updateWelcome() {
    const hasMessages = $('#messages').children.length > 0;
    $('#welcome').classList.toggle('hidden', hasMessages);
  }

  function renderMessages() {
    const box = $('#messages');
    box.innerHTML = '';
    for (const m of state.messages) box.appendChild(buildMessageEl(m));
    updateWelcome();
  }

  function buildAttachmentsEl(attachments) {
    const box = h('div', 'att-list');
    for (const a of attachments) {
      const pill = h('div', 'att-pill');
      const icon = h('span', '', iconForFile(a));
      const name = h('span', '', a.name || 'файл');
      const size = h('small', '', humanSize(a.size || 0));
      pill.append(icon, name, size);
      box.appendChild(pill);
    }
    return box;
  }

  function userInitial() {
    const u = state.user;
    if (!u) return 'Я';
    return String(u.display_name || u.username || 'Я').trim().charAt(0).toUpperCase() || 'Я';
  }

  function buildMessageEl(msg) {
    const wrap = h('div', 'msg ' + msg.role);
    if (msg.id) wrap.dataset.id = msg.id;
    const avatar = h('div', 'avatar ' + (msg.role === 'user' ? 'avatar-user' : 'avatar-ai'), msg.role === 'user' ? userInitial() : '✦');
    const body = h('div', 'msg-body');
    const bubble = h('div', 'bubble');

    if (msg.role === 'user') {
      if (msg.content) {
        const t = h('div', 'user-text', msg.content);
        bubble.appendChild(t);
      }
      if (msg.attachments && msg.attachments.length) bubble.appendChild(buildAttachmentsEl(msg.attachments));
    } else {
      const md = h('div', 'md');
      md.innerHTML = renderMarkdown(msg.content || '');
      bubble.appendChild(md);
    }
    body.appendChild(bubble);

    if (msg.role === 'assistant') {
      const meta = h('div', 'msg-meta');
      const time = formatTime(msg.created_at);
      if (time) meta.appendChild(h('span', '', time));
      if (msg.duration_ms) {
        if (meta.children.length) meta.appendChild(dot());
        meta.appendChild(h('span', '', (msg.duration_ms / 1000).toFixed(1) + ' с'));
      }
      if (msg.model) {
        if (meta.children.length) meta.appendChild(dot());
        meta.appendChild(h('span', '', msg.model));
      }
      if (meta.children.length) meta.appendChild(dot());
      const copyBtn = h('button', '', '📋 Копировать');
      copyBtn.type = 'button';
      copyBtn.addEventListener('click', async () => {
        await copyText(msg.content || '');
        copyBtn.textContent = '✓ Скопировано';
        setTimeout(() => { copyBtn.textContent = '📋 Копировать'; }, 1500);
      });
      meta.appendChild(copyBtn);
      body.appendChild(meta);
    }
    wrap.append(avatar, body);
    return wrap;
  }

  function appendLocalMessage(msg) {
    const box = $('#messages');
    box.appendChild(buildMessageEl(msg));
    updateWelcome();
    scrollToBottom(true);
  }

  function appendAssistantPlaceholder() {
    const wrap = h('div', 'msg assistant');
    const avatar = h('div', 'avatar avatar-ai', '✦');
    const body = h('div', 'msg-body');
    const bubble = h('div', 'bubble');
    bubble.innerHTML = '<div class="stream-label"><span class="stream-dots"><i></i><i></i><i></i></span><span>Astra печатает…</span></div>';
    body.appendChild(bubble);
    wrap.append(avatar, body);
    $('#messages').appendChild(wrap);
    updateWelcome();
    scrollToBottom(true);
    return { wrap, body, bubble, finalized: false, raf: 0, pendingText: '' };
  }

  function updateStreamingAi(ctx, text) {
    if (ctx.finalized || !text) return;
    ctx.pendingText = text;
    if (ctx.raf) return;
    ctx.raf = requestAnimationFrame(() => {
      ctx.raf = 0;
      if (ctx.finalized) return;
      ctx.bubble.innerHTML = '<div class="md">' + renderMarkdown(ctx.pendingText) + '<span class="cursor-blink"></span></div>';
      scrollToBottom();
    });
  }

  function showCodeMode(ctx) {
    if (ctx.finalized) return;
    if (ctx.raf) { cancelAnimationFrame(ctx.raf); ctx.raf = 0; }
    ctx.bubble.innerHTML =
      '<div class="code-loading">' +
        '<div class="code-loading-top">' +
          '<div class="code-loading-icon">⌘</div>' +
          '<div class="code-loading-text"><b>Генерирую ответ с кодом…</b><small>Ответ с кодом не стримится — скоро появится целиком</small></div>' +
        '</div>' +
        '<div class="code-loading-bar"></div>' +
      '</div>';
    scrollToBottom();
  }

  function finalizeAssistant(ctx, msg) {
    if (ctx.finalized) return;
    ctx.finalized = true;
    if (ctx.raf) cancelAnimationFrame(ctx.raf);
    ctx.wrap.replaceWith(buildMessageEl(msg));
    scrollToBottom();
  }

  function showStreamError(ctx, message) {
    if (ctx.finalized) return;
    ctx.finalized = true;
    if (ctx.raf) cancelAnimationFrame(ctx.raf);
    ctx.bubble.classList.add('error-bubble');
    ctx.bubble.innerHTML = '<div class="md"><p>⚠️ ' + escapeHtml(message) + '</p></div>';
    scrollToBottom();
  }

  function updateComposerState() {
    const btn = $('#btn-send');
    const attach = $('#btn-attach');
    btn.classList.toggle('loading', state.streaming);
    btn.disabled = state.streaming;
    attach.disabled = state.streaming;
  }

  async function sendMessage(textOverride) {
    if (state.streaming) return;
    const input = $('#message-input');
    const content = (typeof textOverride === 'string' ? textOverride : input.value).trim();
    const files = state.pendingFiles.filter(f => f.status === 'done');
    if (state.pendingFiles.some(f => f.status === 'uploading')) {
      toast('Файлы ещё загружаются — секунду…');
      return;
    }
    if (!content && !files.length) {
      if (input) input.focus();
      return;
    }
    if (state.view !== 'chat') switchView('chat');
    closeSidebar();

    if (typeof textOverride !== 'string') {
      input.value = '';
      autoResizeInput();
    }
    state.streaming = true;
    updateComposerState();

    const userMsg = {
      id: null,
      role: 'user',
      content: content || 'Проанализируй прикреплённые файлы.',
      attachments: files.map(f => ({ id: f.id, name: f.name, ext: f.ext, size: f.size, kind: f.kind })),
      created_at: new Date().toISOString(),
    };
    state.messages.push(userMsg);
    appendLocalMessage(userMsg);
    const aiCtx = appendAssistantPlaceholder();

    state.pendingFiles = [];
    renderFileChips();

    const requestBody = {
      chat_id: state.currentChatId,
      content: content,
      attachment_ids: files.map(f => f.id),
    };

    let resp;
    try {
      resp = await fetch('/api/chat/stream', {
        method: 'POST',
        headers: Object.assign(
          { 'Content-Type': 'application/json' },
          state.token ? { 'Authorization': 'Bearer ' + state.token } : {}
        ),
        body: JSON.stringify(requestBody),
      });
    } catch (e) {
      showStreamError(aiCtx, 'Нет соединения с сервером. Проверь, что он запущен, и попробуй снова.');
      state.streaming = false;
      updateComposerState();
      return;
    }

    if (resp.status === 401) {
      showStreamError(aiCtx, 'Сессия истекла — войди снова.');
      state.streaming = false;
      updateComposerState();
      onUnauthorized();
      return;
    }

    if (!resp.ok) {
      let msg = 'Ошибка запроса';
      try {
        const d = await resp.json();
        if (d && d.detail && typeof d.detail === 'string') msg = d.detail;
      } catch (e) { /* ignore */ }
      showStreamError(aiCtx, msg);
      state.streaming = false;
      updateComposerState();
      return;
    }

    const reader = resp.body.getReader();
    const decoder = new TextDecoder('utf-8');
    let buffer = '';
    let fullText = '';
    let codeMode = false;
    let gotDone = false;

    const handleLine = (line) => {
      const trimmed = line.trim();
      if (!trimmed) return;
      let evt;
      try { evt = JSON.parse(trimmed); } catch (e) { return; }
      if (evt.type === 'meta') {
        if (!state.currentChatId && evt.chat_id) state.currentChatId = evt.chat_id;
        if (evt.chat) {
          state.currentChat = evt.chat;
          renderHeader();
          renderPromptBanner();
        }
        if (evt.user_message && !userMsg.id) userMsg.id = evt.user_message.id;
      } else if (evt.type === 'delta') {
        if (codeMode) return;
        fullText += evt.text || '';
        updateStreamingAi(aiCtx, fullText);
      } else if (evt.type === 'code_mode') {
        codeMode = true;
        fullText = '';
        showCodeMode(aiCtx);
      } else if (evt.type === 'done') {
        gotDone = true;
        const finalMsg = evt.message;
        finalizeAssistant(aiCtx, finalMsg);
        state.messages.push(finalMsg);
        if (evt.chat) state.currentChat = evt.chat;
        renderHeader();
        renderPromptBanner();
      } else if (evt.type === 'error') {
        showStreamError(aiCtx, evt.message || 'Ошибка генерации');
      }
    };

    try {
      while (true) {
        const chunk = await reader.read();
        if (chunk.value) buffer += decoder.decode(chunk.value, { stream: true });
        let nl;
        while ((nl = buffer.indexOf('\n')) >= 0) {
          handleLine(buffer.slice(0, nl));
          buffer = buffer.slice(nl + 1);
        }
        if (chunk.done) break;
      }
      if (buffer.trim()) handleLine(buffer);
    } catch (e) {
      if (!gotDone) showStreamError(aiCtx, 'Соединение прервалось. Попробуй отправить сообщение ещё раз.');
    }

    state.streaming = false;
    updateComposerState();
    scrollToBottom(true);
    try {
      await loadChats();
    } catch (e) { /* ignore */ }
    if (state.currentChat) {
      renderHeader();
      renderPromptBanner();
    }
  }

  /* ───────────────────────── Файлы ───────────────────────── */

  let fileSeq = 0;

  function renderFileChips() {
    const box = $('#file-chips');
    box.innerHTML = '';
    for (const f of state.pendingFiles) {
      const chip = h('div', 'file-chip' + (f.status === 'uploading' ? ' uploading' : f.status === 'error' ? ' error' : ''));
      const icon = h('span', 'fc-icon', f.status === 'uploading' ? '' : f.status === 'error' ? '⚠️' : iconForFile(f));
      if (f.status === 'uploading') icon.appendChild(h('span', 'spinner-small'));
      const name = h('span', 'fc-name', f.name);
      const size = h('span', 'fc-size', f.status === 'uploading' ? 'загрузка…' : f.status === 'error' ? 'ошибка' : humanSize(f.size));
      const x = h('button', 'file-chip-x', '✕');
      x.type = 'button';
      x.title = 'Убрать файл';
      x.addEventListener('click', () => {
        state.pendingFiles = state.pendingFiles.filter(item => item.localId !== f.localId);
        renderFileChips();
      });
      chip.append(icon, name, size, x);
      box.appendChild(chip);
    }
  }

  async function uploadOne(file, item) {
    const fd = new FormData();
    fd.append('files', file, file.name);
    try {
      const data = await api('/api/upload', { method: 'POST', formData: fd });
      const rec = (data.files || [])[0];
      if (!rec) throw new ApiError((data.errors && data.errors[0]) || 'Не удалось загрузить файл', 400);
      Object.assign(item, {
        id: rec.id,
        name: rec.name,
        ext: rec.ext,
        size: rec.size,
        kind: rec.kind,
        status: 'done',
      });
      if (data.errors && data.errors.length) toast(data.errors[0], 'error');
    } catch (e) {
      item.status = 'error';
      toast('«' + file.name + '»: ' + (e.message || 'ошибка загрузки'), 'error');
    }
    renderFileChips();
  }

  function addFiles(fileList) {
    if (state.streaming) {
      toast('Дождись окончания ответа, затем прикрепи файлы');
      return;
    }
    const files = Array.from(fileList || []);
    if (!files.length) return;
    for (const file of files) {
      if (state.pendingFiles.length >= MAX_FILES) {
        toast('Можно прикрепить не больше ' + MAX_FILES + ' файлов за раз', 'error');
        break;
      }
      if (!isAllowedFile(file.name)) {
        toast('Формат «' + file.name + '» не поддерживается', 'error');
        continue;
      }
      if (file.size === 0) {
        toast('«' + file.name + '» — пустой файл', 'error');
        continue;
      }
      if (file.size > MAX_FILE_SIZE) {
        toast('«' + file.name + '» больше 5 МБ', 'error');
        continue;
      }
      const ext = extOf(file.name);
      const item = {
        localId: 'lf_' + (++fileSeq),
        name: file.name,
        size: file.size,
        ext: ext,
        kind: kindForExt(ext),
        status: 'uploading',
      };
      state.pendingFiles.push(item);
      renderFileChips();
      uploadOne(file, item);
    }
  }

  /* ───────────────────────── Промпты ───────────────────────── */

  async function loadPrompts() {
    const data = await api('/api/prompts');
    state.prompts = data.prompts || [];
    renderPromptsFilters();
    renderPrompts();
  }

  function renderPromptsFilters() {
    const wrap = $('#prompt-filters');
    wrap.innerHTML = '';
    const cats = Array.from(new Set(state.prompts.map(p => p.category).filter(Boolean)));
    const defs = [{ key: 'all', label: 'Все' }, { key: 'mine', label: '👤 Мои' }].concat(cats.map(c => ({ key: c, label: c })));
    if (!defs.some(d => d.key === state.promptFilter)) state.promptFilter = 'all';
    for (const def of defs) {
      const b = h('button', 'chip' + (state.promptFilter === def.key ? ' active' : ''), def.label);
      b.type = 'button';
      b.addEventListener('click', () => {
        state.promptFilter = def.key;
        renderPromptsFilters();
        renderPrompts();
      });
      wrap.appendChild(b);
    }
  }

  function filteredPrompts() {
    const q = state.promptQuery.trim().toLowerCase();
    return state.prompts.filter(p => {
      if (state.promptFilter === 'mine') {
        if (!p.is_owner) return false;
      } else if (state.promptFilter !== 'all' && p.category !== state.promptFilter) {
        return false;
      }
      if (q) {
        const hay = [p.title, p.description, p.category, p.author && p.author.display_name, p.author && p.author.username].join(' ').toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });
  }

  function renderPrompts() {
    const grid = $('#prompts-grid');
    grid.innerHTML = '';
    const items = filteredPrompts();
    if (!items.length) {
      const empty = h('div', 'empty');
      empty.style.gridColumn = '1 / -1';
      empty.appendChild(h('div', 'empty-icon', state.prompts.length ? '🔍' : '📚'));
      empty.appendChild(h('h3', '', state.prompts.length ? 'Ничего не найдено' : 'Библиотека пока пуста'));
      empty.appendChild(h('p', '', state.prompts.length
        ? 'Попробуй изменить запрос или выбрать другой фильтр.'
        : 'Добавь первый промпт — им смогут пользоваться все. Можно скрыть текст от других, оставив только название и описание.'));
      const addBtn = h('button', 'btn btn-primary', '＋ Добавить промпт');
      addBtn.type = 'button';
      addBtn.addEventListener('click', () => openPromptModal('add'));
      empty.appendChild(addBtn);
      grid.appendChild(empty);
      return;
    }
    for (const p of items) grid.appendChild(buildPromptCard(p));
  }

  function buildPromptCard(p) {
    const card = h('article', 'prompt-card');

    const top = h('div', 'prompt-card-top');
    top.appendChild(h('span', 'prompt-cat', '🏷 ' + (p.category || 'Другое')));
    if (p.content_hidden) {
      if (p.is_owner) top.appendChild(h('span', 'prompt-lock own-lock', '🔒 Ты скрыл текст'));
      else top.appendChild(h('span', 'prompt-lock hidden-lock', '🔒 Текст скрыт'));
    } else if (p.is_owner) {
      top.appendChild(h('span', 'prompt-lock own-lock', '👤 Твой промпт'));
    }
    card.appendChild(top);

    card.appendChild(h('h3', 'prompt-card-title', p.title));
    if (p.description) card.appendChild(h('p', 'prompt-card-desc', p.description));

    if (p.content !== null && p.content !== undefined) {
      const details = h('details', 'prompt-content');
      details.appendChild(h('summary', '', 'Показать текст промпта'));
      const pre = h('pre', '', p.content);
      details.appendChild(pre);
      card.appendChild(details);
    } else {
      card.appendChild(h('div', 'prompt-hidden-note',
        '🔒 Содержимое скрыто автором. Промпт можно применить — ИИ получит его текст, но он не будет тебе показан.'));
    }

    const foot = h('div', 'prompt-card-foot');
    const author = h('div', 'prompt-author');
    const authorName = (p.author && (p.author.display_name || p.author.username)) || 'Автор';
    const av = h('div', 'avatar avatar-ai', String(authorName).trim().charAt(0).toUpperCase() || 'A');
    av.style.width = '24px';
    av.style.height = '24px';
    av.style.fontSize = '11px';
    const an = h('span', '', authorName);
    an.title = p.author && p.author.username ? '@' + p.author.username : '';
    author.append(av, an);
    foot.appendChild(author);
    foot.appendChild(h('span', 'prompt-uses', '📊 ' + (p.uses || 0) + ' ' + plural(p.uses || 0, ['применение', 'применения', 'применений'])));
    card.appendChild(foot);

    const actions = h('div', 'prompt-actions');
    const applyBtn = h('button', 'btn btn-accent', '✨ Применить');
    applyBtn.type = 'button';
    applyBtn.addEventListener('click', () => applyPrompt(p));
    actions.appendChild(applyBtn);
    card.appendChild(actions);

    if (p.is_owner) {
      const ownerRow = h('div', 'prompt-owner-row');
      const editBtn = h('button', 'btn btn-ghost', '✏️ Изменить');
      editBtn.type = 'button';
      editBtn.addEventListener('click', () => openPromptModal('edit', p));
      const toggleBtn = h('button', 'btn btn-ghost', p.content_hidden ? '🌐 Открыть текст' : '🔒 Скрыть текст');
      toggleBtn.type = 'button';
      toggleBtn.addEventListener('click', () => togglePromptHidden(p));
      const delBtn = h('button', 'btn btn-danger', '🗑');
      delBtn.type = 'button';
      delBtn.title = 'Удалить промпт';
      delBtn.style.flex = '0 0 auto';
      delBtn.addEventListener('click', () => confirmDeletePrompt(p));
      ownerRow.append(editBtn, toggleBtn, delBtn);
      card.appendChild(ownerRow);
    }
    return card;
  }

  async function applyPrompt(p) {
    if (state.streaming) { toast('Дождись окончания ответа'); return; }
    try {
      let res;
      const useCurrent = state.currentChatId && state.messages.length === 0;
      if (useCurrent) {
        res = await api('/api/chats/' + state.currentChatId, { method: 'PATCH', body: { prompt_id: p.id } });
      } else {
        res = await api('/api/chats', { method: 'POST', body: { prompt_id: p.id } });
        state.currentChatId = res.chat.id;
        state.currentChat = res.chat;
        state.messages = [];
      }
      state.currentChat = res.chat;
      state.pendingFiles = [];
      renderFileChips();
      await loadChats();
      switchView('chat');
      renderHeader();
      renderPromptBanner();
      renderMessages();
      updateComposerState();
      closeSidebar();
      toast('Промпт «' + p.title + '» применён ✨', 'success');
      setTimeout(() => { const inp = $('#message-input'); if (inp) inp.focus(); }, 80);
      loadPrompts().catch(() => {});
    } catch (e) {
      toast(e.message || 'Не удалось применить промпт', 'error');
    }
  }

  function openPromptModal(mode, prompt) {
    state.promptModalMode = mode;
    state.editingPromptId = prompt ? prompt.id : null;
    const cats = ['Программирование', 'Тексты', 'Бизнес', 'Учёба', 'Творчество', 'Другое'];
    const p = prompt || { title: '', description: '', content: '', category: 'Другое', content_hidden: false };
    const isEdit = mode === 'edit';
    const catOptions = cats.map(c => '<option value="' + escapeAttr(c) + '"' + (c === p.category ? ' selected' : '') + '>' + escapeHtml(c) + '</option>').join('');
    openModal(
      '<div class="modal-head"><h3>' + (isEdit ? '✏️ Редактировать промпт' : '📝 Новый промпт') + '</h3><button type="button" class="modal-close" data-close-modal>✕</button></div>' +
      '<form id="prompt-form" class="modal-body" novalidate>' +
        '<label class="field"><span>Название</span><input id="pf-title" type="text" maxlength="80" placeholder="Например: Ревью Python-кода" value="' + escapeAttr(p.title) + '"></label>' +
        '<div class="field-row">' +
          '<label class="field"><span>Категория</span><select id="pf-category">' + catOptions + '</select></label>' +
          '<label class="field"><span>Короткое описание <em>(необязательно)</em></span><input id="pf-desc" type="text" maxlength="300" placeholder="О чём этот промпт" value="' + escapeAttr(p.description) + '"></label>' +
        '</div>' +
        '<label class="field"><span>Текст промпта</span><textarea id="pf-content" maxlength="12000" placeholder="Опиши роль, задачу, формат ответа и правила…">' + escapeHtml(p.content || '') + '</textarea></label>' +
        '<div class="char-count"><span id="pf-count">' + (p.content || '').length + '</span> / 12000</div>' +
        '<div class="switch-row">' +
          '<div><b>🔒 Скрыть содержимое от других</b><small>Другие увидят название и описание, но не текст. При этом любой сможет применить промпт к своему чату — ИИ получит его текст, не показывая его.</small></div>' +
          '<label class="switch"><input id="pf-hidden" type="checkbox"' + (p.content_hidden ? ' checked' : '') + '><span class="switch-track"></span></label>' +
        '</div>' +
        '<div id="pf-error" class="form-error hidden"></div>' +
      '</form>' +
      '<div class="modal-foot">' +
        '<button class="btn btn-ghost" type="button" data-close-modal>Отмена</button>' +
        '<button class="btn btn-primary" id="pf-save" type="button">' + (isEdit ? 'Сохранить' : 'Опубликовать') + '</button>' +
      '</div>'
    );
    const contentEl = $('#pf-content');
    contentEl.addEventListener('input', () => {
      $('#pf-count').textContent = contentEl.value.length;
      autoGrow(contentEl);
    });
    autoGrow(contentEl);
    $('#pf-save').addEventListener('click', savePromptFromModal);
    $('#prompt-form').addEventListener('submit', (e) => { e.preventDefault(); savePromptFromModal(); });
    setTimeout(() => { const t = $('#pf-title'); if (t) t.focus(); }, 70);
  }

  function promptFormError(msg) {
    const e = $('#pf-error');
    if (!e) return;
    e.textContent = msg;
    e.classList.remove('hidden');
  }

  async function savePromptFromModal() {
    const title = $('#pf-title').value.trim();
    const description = $('#pf-desc').value.trim();
    const content = $('#pf-content').value.trim();
    const category = $('#pf-category').value;
    const is_hidden = $('#pf-hidden').checked;
    const errEl = $('#pf-error');
    errEl.classList.add('hidden');
    if (title.length < 2) { promptFormError('Название должно быть не короче 2 символов'); return; }
    if (content.length < 5) { promptFormError('Текст промпта слишком короткий (минимум 5 символов)'); return; }
    const btn = $('#pf-save');
    const oldLabel = btn.textContent;
    btn.disabled = true;
    btn.textContent = 'Сохраняю…';
    try {
      let res;
      if (state.promptModalMode === 'edit' && state.editingPromptId) {
        res = await api('/api/prompts/' + state.editingPromptId, {
          method: 'PATCH',
          body: { title, description, content, category, is_hidden },
        });
        toast('Промпт обновлён ✨', 'success');
      } else {
        res = await api('/api/prompts', {
          method: 'POST',
          body: { title, description, content, category, is_hidden },
        });
        toast('Промпт опубликован ✨', 'success');
      }
      if (res && res.prompt && state.currentChat && state.currentChat.prompt_id === res.prompt.id) {
        state.currentChat.prompt_title = res.prompt.title;
        renderPromptBanner();
      }
      closeModal();
      await loadPrompts();
    } catch (e) {
      promptFormError(e.message || 'Не удалось сохранить промпт');
      btn.disabled = false;
      btn.textContent = oldLabel;
    }
  }

  async function togglePromptHidden(p) {
    try {
      const res = await api('/api/prompts/' + p.id, { method: 'PATCH', body: { is_hidden: !p.content_hidden } });
      toast(res.prompt.content_hidden ? '🔒 Текст промпта скрыт от других' : '🌐 Текст промпта теперь видят все', 'success');
      await loadPrompts();
    } catch (e) { toast(e.message, 'error'); }
  }

  function confirmDeletePrompt(p) {
    confirmDialog({
      title: 'Удалить промпт?',
      text: 'Промпт «' + p.title + '» будет удалён из библиотеки. Чаты, где он применялся, продолжат работать без него.',
      confirmText: 'Удалить',
      danger: true,
      onConfirm: async () => {
        await api('/api/prompts/' + p.id, { method: 'DELETE' });
        if (state.currentChat && state.currentChat.prompt_id === p.id) {
          state.currentChat.prompt_id = null;
          state.currentChat.prompt_title = null;
          renderPromptBanner();
        }
        await loadPrompts();
        toast('Промпт удалён');
      },
    });
  }

  /* ───────────────────────── Настройки ───────────────────────── */

  async function openSettingsModal() {
    if (!state.user) return;
    try {
      const data = await api('/api/me');
      state.user = data.user;
      state.stats = data.stats;
      if (data.model) state.model = data.model;
      renderUserCard();
    } catch (e) { /* показываем то, что уже есть */ }
    const u = state.user;
    const s = state.stats || { chats: 0, messages: 0, prompts: 0, files: 0 };
    const temp = Number(u.temperature);
    const memVals = [10, 20, 40, 60];
    const memOptions = memVals.map(n => '<option value="' + n + '"' + (Number(u.history_limit) === n ? ' selected' : '') + '>' + n + ' сообщений</option>').join('')
      + (memVals.includes(Number(u.history_limit)) ? '' : '<option value="' + Number(u.history_limit) + '" selected>' + Number(u.history_limit) + ' сообщений</option>');
    const security = u.has_password
      ? '<div class="settings-section">' +
          '<h4>Безопасность</h4>' +
          '<button type="button" class="link-btn" id="toggle-pwd">🔑 Изменить пароль</button>' +
          '<div id="pwd-fields" class="hidden" style="margin-top:10px">' +
            '<label class="field"><span>Текущий пароль</span><input id="pwd-old" type="password" autocomplete="current-password"></label>' +
            '<label class="field"><span>Новый пароль</span><input id="pwd-new" type="password" autocomplete="new-password" placeholder="минимум 6 символов"></label>' +
            '<button type="button" class="btn btn-accent btn-sm" id="btn-save-pwd">Сохранить пароль</button>' +
          '</div>' +
        '</div>'
      : '';
    openModal(
      '<div class="modal-head"><h3>⚙️ Профиль и настройки</h3><button type="button" class="modal-close" data-close-modal>✕</button></div>' +
      '<div class="modal-body">' +
        '<div class="settings-section">' +
          '<h4>Профиль</h4>' +
          '<label class="field"><span>Отображаемое имя</span><input id="set-name" type="text" maxlength="60" value="' + escapeAttr(u.display_name || '') + '"></label>' +
          '<p class="settings-tip">Ник для входа: <b>@' + escapeHtml(u.username) + '</b>' + (u.via_telegram ? ' · вход через Telegram' : '') + '</p>' +
        '</div>' +
        '<div class="settings-section">' +
          '<h4>Поведение ИИ</h4>' +
          '<label class="field"><span>🌡 Креативность (temperature)</span>' +
            '<div class="range-row"><input id="set-temp" type="range" min="0" max="2" step="0.1" value="' + temp + '"><span class="range-value" id="set-temp-val">' + temp.toFixed(1) + '</span></div>' +
          '</label>' +
          '<label class="field"><span>💾 Память диалога</span><select id="set-mem">' + memOptions + '</select></label>' +
          '<p class="settings-tip">Ниже креативность — точнее и стабильнее ответы, выше — больше творчества и неожиданных идей.</p>' +
        '</div>' +
        '<div class="settings-section">' +
          '<h4>Статистика</h4>' +
          '<div class="stat-grid">' +
            '<div class="stat-card"><b>' + Number(s.chats || 0) + '</b><small>чатов</small></div>' +
            '<div class="stat-card"><b>' + Number(s.messages || 0) + '</b><small>сообщений</small></div>' +
            '<div class="stat-card"><b>' + Number(s.prompts || 0) + '</b><small>промптов</small></div>' +
            '<div class="stat-card"><b>' + Number(s.files || 0) + '</b><small>файлов</small></div>' +
          '</div>' +
        '</div>' +
        security +
        '<div id="set-error" class="form-error hidden"></div>' +
      '</div>' +
      '<div class="modal-foot">' +
        '<button class="btn btn-ghost" type="button" id="set-logout">Выйти</button>' +
        '<button class="btn btn-primary" type="button" id="set-save">Сохранить</button>' +
      '</div>'
    );

    const tempInput = $('#set-temp');
    tempInput.addEventListener('input', () => { $('#set-temp-val').textContent = Number(tempInput.value).toFixed(1); });

    const togglePwd = $('#toggle-pwd');
    if (togglePwd) togglePwd.addEventListener('click', () => $('#pwd-fields').classList.toggle('hidden'));

    const savePwd = $('#btn-save-pwd');
    if (savePwd) {
      savePwd.addEventListener('click', async () => {
        const err = $('#set-error');
        err.classList.add('hidden');
        const oldPwd = $('#pwd-old').value;
        const newPwd = $('#pwd-new').value;
        if (!oldPwd || newPwd.length < 6) {
          err.textContent = 'Введи текущий пароль и новый пароль (минимум 6 символов)';
          err.classList.remove('hidden');
          return;
        }
        savePwd.disabled = true;
        try {
          await api('/api/me/password', { method: 'POST', body: { old_password: oldPwd, new_password: newPwd } });
          $('#pwd-old').value = '';
          $('#pwd-new').value = '';
          $('#pwd-fields').classList.add('hidden');
          toast('Пароль изменён 🔐', 'success');
        } catch (e) {
          err.textContent = e.message || 'Не удалось изменить пароль';
          err.classList.remove('hidden');
        } finally { savePwd.disabled = false; }
      });
    }

    $('#set-logout').addEventListener('click', logout);

    $('#set-save').addEventListener('click', async () => {
      const btn = $('#set-save');
      const err = $('#set-error');
      err.classList.add('hidden');
      btn.disabled = true;
      btn.textContent = 'Сохраняю…';
      try {
        const data = await api('/api/me', {
          method: 'PATCH',
          body: {
            display_name: $('#set-name').value.trim(),
            temperature: parseFloat(tempInput.value),
            history_limit: parseInt($('#set-mem').value, 10),
          },
        });
        state.user = data.user;
        state.stats = data.stats;
        renderUserCard();
        closeModal();
        toast('Настройки сохранены ✨', 'success');
      } catch (e) {
        err.textContent = e.message || 'Не удалось сохранить настройки';
        err.classList.remove('hidden');
        btn.disabled = false;
        btn.textContent = 'Сохранить';
      }
    });
  }

  /* ───────────────────────── Модальные окна ───────────────────────── */

  function openModal(html, opts = {}) {
    const root = $('#modal-root');
    const card = $('#modal-card');
    card.className = 'modal-card' + (opts.small ? ' modal-sm' : '');
    card.innerHTML = html;
    root.classList.remove('hidden');
  }

  function closeModal() {
    const root = $('#modal-root');
    if (!root) return;
    root.classList.add('hidden');
    $('#modal-card').innerHTML = '';
  }

  function confirmDialog({ title, text, confirmText = 'Подтвердить', danger = true, onConfirm }) {
    openModal(
      '<div class="modal-head"><h3>' + escapeHtml(title) + '</h3><button type="button" class="modal-close" data-close-modal>✕</button></div>' +
      '<div class="modal-body"><p style="margin:0;color:var(--text-2);line-height:1.6">' + escapeHtml(text) + '</p></div>' +
      '<div class="modal-foot">' +
        '<button class="btn btn-ghost" type="button" data-close-modal>Отмена</button>' +
        '<button class="btn ' + (danger ? 'btn-danger' : 'btn-primary') + '" type="button" id="confirm-ok">' + escapeHtml(confirmText) + '</button>' +
      '</div>',
      { small: true }
    );
    const ok = $('#confirm-ok');
    ok.addEventListener('click', async () => {
      ok.disabled = true;
      ok.textContent = 'Секунду…';
      try {
        await onConfirm();
        closeModal();
      } catch (e) {
        ok.disabled = false;
        ok.textContent = confirmText;
        toast(e.message || 'Ошибка', 'error');
      }
    });
  }

  /* ───────────────────────── Ввод сообщений ───────────────────────── */

  function autoResizeInput() {
    const ta = $('#message-input');
    if (!ta) return;
    ta.style.height = 'auto';
    ta.style.height = Math.min(ta.scrollHeight, 180) + 'px';
  }

  function autoGrow(ta) {
    if (!ta) return;
    ta.style.height = 'auto';
    ta.style.height = Math.min(Math.max(ta.scrollHeight, 110), 340) + 'px';
  }

  /* ───────────────────────── События ───────────────────────── */

  function bindEvents() {
    // авторизация
    $$('.auth-tab').forEach(tab => tab.addEventListener('click', () => setAuthMode(tab.dataset.mode)));
    $('#auth-form').addEventListener('submit', onAuthSubmit);

    // сайдбар
    $('#btn-open-sidebar').addEventListener('click', openSidebar);
    const open2 = $('#btn-open-sidebar-2');
    if (open2) open2.addEventListener('click', openSidebar);
    $('#btn-close-sidebar').addEventListener('click', closeSidebar);
    $('#sidebar-overlay').addEventListener('click', closeSidebar);
    $('#btn-new-chat').addEventListener('click', startNewChat);
    $('#btn-refresh-chats').addEventListener('click', () => { loadChats().then(() => toast('Список чатов обновлён')).catch(e => toast(e.message, 'error')); });
    $('#btn-settings').addEventListener('click', openSettingsModal);
    $('#btn-logout').addEventListener('click', logout);

    // навигация
    $$('.nav-item').forEach(btn => btn.addEventListener('click', () => {
      switchView(btn.dataset.view);
      closeSidebar();
    }));

    // чат
    const input = $('#message-input');
    input.addEventListener('input', autoResizeInput);
    input.addEventListener('keydown', (e) => {
      if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) {
        e.preventDefault();
        sendMessage();
      }
    });
    $('#btn-send').addEventListener('click', () => sendMessage());
    $('#btn-clear-prompt').addEventListener('click', clearActivePrompt);

    // подсказки на приветственном экране
    $$('.suggestion').forEach(btn => btn.addEventListener('click', () => {
      const prompt = btn.dataset.prompt || '';
      if (prompt) sendMessage(prompt);
    }));

    // файлы
    const fileInput = $('#file-input');
    fileInput.setAttribute('accept', ALLOWED_ACCEPT);
    $('#btn-attach').addEventListener('click', () => fileInput.click());
    fileInput.addEventListener('change', () => {
      addFiles(fileInput.files);
      fileInput.value = '';
    });

    // drag & drop
    let dragDepth = 0;
    window.addEventListener('dragenter', (e) => {
      if (!e.dataTransfer || !Array.from(e.dataTransfer.types || []).includes('Files')) return;
      e.preventDefault();
      dragDepth++;
      const comp = $('#composer');
      if (comp && !$('#view-chat').classList.contains('hidden')) comp.classList.add('dragover');
    });
    window.addEventListener('dragover', (e) => {
      if (e.dataTransfer && Array.from(e.dataTransfer.types || []).includes('Files')) e.preventDefault();
    });
    window.addEventListener('dragleave', (e) => {
      if (dragDepth > 0) dragDepth--;
      if (dragDepth <= 0) { dragDepth = 0; const comp = $('#composer'); if (comp) comp.classList.remove('dragover'); }
    });
    window.addEventListener('drop', (e) => {
      if (!e.dataTransfer || !e.dataTransfer.files || !e.dataTransfer.files.length) return;
      e.preventDefault();
      dragDepth = 0;
      const comp = $('#composer');
      if (comp) comp.classList.remove('dragover');
      addFiles(e.dataTransfer.files);
    });

    // промпты
    $('#btn-add-prompt').addEventListener('click', () => openPromptModal('add'));
    $('#prompt-search').addEventListener('input', (e) => {
      state.promptQuery = e.target.value;
      renderPrompts();
    });

    // модальные окна
    $('#modal-root').addEventListener('click', (e) => {
      if (e.target.closest('[data-close-modal]')) closeModal();
    });
    document.addEventListener('keydown', (e) => {
      if (e.key === 'Escape') {
        if (!$('#modal-root').classList.contains('hidden')) closeModal();
        else closeSidebar();
      }
    });

    // делегирование: кнопки в блоках кода и спойлеры
    document.addEventListener('click', async (e) => {
      const codeBtn = e.target.closest('.code-btn');
      if (codeBtn) {
        const block = codeBtn.closest('.code-block');
        const rawEl = block ? block.querySelector('.code-raw') : null;
        const raw = rawEl ? rawEl.value : '';
        const langEl = block ? block.querySelector('.code-lang') : null;
        const lang = langEl ? langEl.textContent.trim() : '';
        if (codeBtn.dataset.action === 'copy') {
          const ok = await copyText(raw);
          codeBtn.textContent = ok ? 'Скопировано ✓' : 'Не вышло';
          setTimeout(() => { codeBtn.textContent = 'Копировать'; }, 1600);
        } else if (codeBtn.dataset.action === 'download') {
          downloadText(suggestFilename(lang), raw);
        }
        return;
      }
      const spoiler = e.target.closest('.md .spoiler');
      if (spoiler) spoiler.classList.toggle('revealed');
    });
  }

  /* ───────────────────────── Старт ───────────────────────── */

  async function boot() {
    setupTelegram();
    bindEvents();
    setAuthMode('login');

    const tgInitData = tg && tg.initData ? tg.initData : '';
    if (!state.token && tgInitData) {
      try {
        const data = await api('/api/tg_auth', { method: 'POST', body: { init_data: tgInitData }, auth: false });
        applySession(data);
      } catch (e) {
        console.warn('Telegram auth failed:', e.message);
      }
    }

    if (state.token) {
      try {
        const data = await api('/api/me');
        state.user = data.user;
        state.stats = data.stats;
        state.model = data.model;
        await enterApp();
        hideBoot();
        return;
      } catch (e) {
        if (e.status === 401) {
          clearSession();
          hideBoot();
          showAuth('Сессия истекла — войди снова.');
          return;
        }
      }
    }
    hideBoot();
    showAuth();
  }

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', boot);
  else boot();
})();
