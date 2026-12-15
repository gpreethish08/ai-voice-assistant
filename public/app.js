const plusWrap = $("plusWrap");
const plusMenuBtn = $("plusMenuBtn");
const plusMenu = $("plusMenu");
const uploadImgBtn = $("uploadImgBtn");
const shotBtn = $("shotBtn");
const imgInput = $("imgInput");
const imgPreviewWrap = $("imgPreviewWrap");
const imgPreviewThumb = $("imgPreviewThumb");
const imgPreviewInfo = $("imgPreviewInfo");
const clearImgBtn = $("clearImgBtn");

const MAX_IMG_DIMENSION = 1600;
const MAX_IMG_UPLOAD_BYTES = 1950000;
let pendingImage = null;
let mermaidInitialized = false;
let mermaidSeq = 0;

function ensureMermaidInit() {
  if (mermaidInitialized || typeof mermaid === "undefined") return false;
  mermaid.initialize({
    startOnLoad: false,
    securityLevel: "strict",
    theme: "default",
    htmlLabels: false,
    flowchart: { htmlLabels: false, useMaxWidth: true },
    themeVariables: {
      primaryColor: "#ede9fe",
      primaryBorderColor: "#7c3aed",
      primaryTextColor: "#1e1b4b",
      lineColor: "#475569",
      secondaryColor: "#e0f2fe",
      tertiaryColor: "#fff1f2",
    },
  });
  mermaidInitialized = true;
  return true;
}

function escapeHtml(str) {
  return String(str || "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function renderFormattedAnswer(el, rawText) {
  const source = String(rawText || "");
  if (typeof marked === "undefined" || typeof DOMPurify === "undefined") {
    el.innerHTML = escapeHtml(source).replace(/\n/g, "<br>");
    return;
  }

  try {
    const codeTokens = [];
    const mathTokens = [];

    let text = source.replace(/```[\s\S]*?```|`[^`\n]+`/g, (m) => {
      const idx = codeTokens.length;
      codeTokens.push(m);
      return `@@SB_CODE_${idx}@@`;
    });

    const stashMath = (match) => {
      const idx = mathTokens.length;
      mathTokens.push(match);
      return `@@SB_MATH_${idx}@@`;
    };

    text = text.replace(/\$\$[\s\S]+?\$\$/g, stashMath);
    text = text.replace(/\\\[[\s\S]+?\\\]/g, stashMath);
    text = text.replace(/\\\([\s\S]+?\\\)/g, stashMath);
    text = text.replace(/\$(?!\s)((?:\\\$|[^\n$])+?)(?<!\s)\$/g, (full, inner) => {
      if (/^\d[\d,.\s]*$/.test(inner.trim())) return full;
      return stashMath(full);
    });

    text = text.replace(/@@SB_CODE_(\d+)@@/g, (_, idx) => codeTokens[Number(idx)] || "");

    const parsedHtml = marked.parse(text, { breaks: true, gfm: true });
    const restoredHtml = parsedHtml.replace(/@@SB_MATH_(\d+)@@/g, (_, idx) =>
      escapeHtml(mathTokens[Number(idx)] || "")
    );

    const safeHtml = DOMPurify.sanitize(restoredHtml, {
      USE_PROFILES: { html: true },
    });
    el.innerHTML = safeHtml;

    if (typeof renderMathInElement === "function") {
      renderMathInElement(el, {
        delimiters: [
          { left: "$$", right: "$$", display: true },
          { left: "\\[", right: "\\]", display: true },
          { left: "\\(", right: "\\)", display: false },
          { left: "$", right: "$", display: false },
        ],
        throwOnError: false,
        strict: false,
      });
    }
  } catch (e) {
    el.innerHTML = escapeHtml(source).replace(/\n/g, "<br>");
  }
}

function sanitizeSvgNode(rawSvg) {
  if (!rawSvg || typeof rawSvg !== "string") return null;
  const parser = new DOMParser();
  const doc = parser.parseFromString(rawSvg.trim(), "image/svg+xml");
  if (doc.querySelector("parsererror")) return null;
  const root = doc.documentElement;
  if (!root || root.tagName.toLowerCase() !== "svg") return null;

  const blockedTags = new Set(["script", "foreignobject", "iframe", "object", "embed", "audio", "video", "link", "meta"]);
  const walk = (el) => {
    for (const child of Array.from(el.children)) {
      const tag = child.tagName.toLowerCase();
      if (blockedTags.has(tag)) {
        child.remove();
      } else {
        walk(child);
      }
    }
    for (const attr of Array.from(el.attributes)) {
      const name = attr.name.toLowerCase();
      const val = (attr.value || "").trim();
      if (name.startsWith("on")) {
        el.removeAttribute(attr.name);
      } else if ((name === "href" || name === "xlink:href") && !val.startsWith("#")) {
        el.removeAttribute(attr.name);
      } else if (name === "style" && /(javascript:|expression\s*\(|url\s*\()/i.test(val)) {
        el.removeAttribute(attr.name);
      }
    }
  };
  walk(root);

  if (!root.getAttribute("xmlns")) {
    root.setAttribute("xmlns", "http://www.w3.org/2000/svg");
  }
  return document.importNode(root, true);
}

function triggerDownload(blob, filename) {
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

function downloadSvgAsFile(svgEl) {
  const xml = new XMLSerializer().serializeToString(svgEl);
  triggerDownload(new Blob([xml], { type: "image/svg+xml;charset=utf-8" }), "study-buddy-diagram.svg");
}

function downloadSvgAsPng(svgEl) {
  const clone = svgEl.cloneNode(true);
  if (!clone.getAttribute("xmlns")) {
    clone.setAttribute("xmlns", "http://www.w3.org/2000/svg");
  }
  const vb = svgEl.viewBox && svgEl.viewBox.baseVal;
  const rect = svgEl.getBoundingClientRect ? svgEl.getBoundingClientRect() : null;
  const w = (vb && vb.width) ? vb.width : (rect && rect.width ? rect.width : (parseFloat(svgEl.getAttribute("width")) || 620));
  const h = (vb && vb.height) ? vb.height : (rect && rect.height ? rect.height : (parseFloat(svgEl.getAttribute("height")) || 320));
  clone.removeAttribute("style");
  clone.setAttribute("width", String(w));
  clone.setAttribute("height", String(h));

  const xml = new XMLSerializer().serializeToString(clone);
  const dataUrl = "data:image/svg+xml;charset=utf-8," + encodeURIComponent(xml);
  const img = new Image();
  img.onload = () => {
    const scale = Math.max(2, Math.min(4, Math.ceil(960 / Math.max(w, 1))));
    const canvas = document.createElement("canvas");
    canvas.width = Math.round(w * scale);
    canvas.height = Math.round(h * scale);
    const ctx = canvas.getContext("2d");
    ctx.fillStyle = "#ffffff";
    ctx.fillRect(0, 0, canvas.width, canvas.height);
    ctx.drawImage(img, 0, 0, canvas.width, canvas.height);
    canvas.toBlob((blob) => {
      if (blob) triggerDownload(blob, "study-buddy-diagram.png");
    }, "image/png");
  };
  img.onerror = () => showError("Could not export PNG from diagram.");
  img.src = dataUrl;
}

async function loadProtectedImage(url, imgEl, dlLink) {
  if (!url) return;
  if (url.startsWith("data:")) {
    imgEl.src = url;
    dlLink.href = url;
    return;
  }
  if (/^https?:\/\//i.test(url)) {
    imgEl.src = url;
    dlLink.href = url;
    dlLink.target = "_blank";
    dlLink.rel = "noopener noreferrer";
    return;
  }
  try {
    const res = await authFetch(url);
    if (!res.ok) return;
    const blob = await res.blob();
    const objUrl = URL.createObjectURL(blob);
    imgEl.src = objUrl;
    dlLink.href = objUrl;
  } catch (e) {}
}

function appendSvgVisualCard(parentEl, safeSvg, extraOpts = {}) {
  const card = document.createElement("div");
  card.className = "visual-card";

  const wrap = document.createElement("div");
  wrap.className = "svg-wrap";
  wrap.appendChild(safeSvg);
  card.appendChild(wrap);

  if (Array.isArray(extraOpts.circuit_netlist) && extraOpts.circuit_netlist.length) {
    const nb = document.createElement("div");
    nb.className = "netlist-box";

    const nt = document.createElement("div");
    nt.className = "netlist-title";
    nt.textContent = (extraOpts.circuit_title ? `${extraOpts.circuit_title} — ` : "") + "Components & Connections";
    nb.appendChild(nt);

    const ul = document.createElement("ul");
    ul.className = "netlist-list";
    for (const line of extraOpts.circuit_netlist) {
      const li = document.createElement("li");
      li.textContent = String(line || "");
      ul.appendChild(li);
    }
    nb.appendChild(ul);
    card.appendChild(nb);
  }

  const dlRow = document.createElement("div");
  dlRow.className = "msg-actions";

  const svgBtn = document.createElement("button");
  svgBtn.type = "button";
  svgBtn.className = "mini-btn";
  svgBtn.textContent = "⬇ SVG";
  svgBtn.onclick = () => downloadSvgAsFile(safeSvg);

  const pngBtn = document.createElement("button");
  pngBtn.type = "button";
  pngBtn.className = "mini-btn";
  pngBtn.textContent = "⬇ PNG";
  pngBtn.onclick = () => downloadSvgAsPng(safeSvg);

  dlRow.appendChild(svgBtn);
  dlRow.appendChild(pngBtn);
  card.appendChild(dlRow);
  parentEl.appendChild(card);
}

function appendMermaidCard(parentEl, mermaidCode) {
  const card = document.createElement("div");
  card.className = "visual-card";

  const wrap = document.createElement("div");
  wrap.className = "svg-wrap";
  const placeholder = document.createElement("span");
  placeholder.className = "me-img-note";
  placeholder.textContent = "Rendering diagram...";
  wrap.appendChild(placeholder);
  card.appendChild(wrap);

  const dlRow = document.createElement("div");
  dlRow.className = "msg-actions";
  dlRow.style.display = "none";
  card.appendChild(dlRow);
  parentEl.appendChild(card);

  if (!ensureMermaidInit()) {
    wrap.innerHTML = "";
    const pre = document.createElement("pre");
    const code = document.createElement("code");
    code.textContent = mermaidCode;
    pre.appendChild(code);
    wrap.appendChild(pre);
    return;
  }

  const renderId = "sb-mmd-" + (++mermaidSeq);
  mermaid.render(renderId, mermaidCode)
    .then(({ svg }) => {
      const safeSvg = sanitizeSvgNode(svg);
      wrap.innerHTML = "";
      if (!safeSvg) {
        const pre = document.createElement("pre");
        pre.textContent = mermaidCode;
        wrap.appendChild(pre);
        return;
      }
      wrap.appendChild(safeSvg);
      dlRow.style.display = "flex";

      const svgBtn = document.createElement("button");
      svgBtn.type = "button";
      svgBtn.className = "mini-btn";
      svgBtn.textContent = "⬇ SVG";
      svgBtn.onclick = () => downloadSvgAsFile(safeSvg);

      const pngBtn = document.createElement("button");
      pngBtn.type = "button";
      pngBtn.className = "mini-btn";
      pngBtn.textContent = "⬇ PNG";
      pngBtn.onclick = () => downloadSvgAsPng(safeSvg);

      dlRow.appendChild(svgBtn);
      dlRow.appendChild(pngBtn);
      chat.scrollTop = chat.scrollHeight;
    })
    .catch(() => {
      wrap.innerHTML = "";
      const pre = document.createElement("pre");
      pre.textContent = mermaidCode;
      wrap.appendChild(pre);
    });
}

function addBubble(text, cls, opts = {}) {
  const div = document.createElement("div");
  div.className = "m " + cls;

  if (cls === "me") {
    let displayText = String(text || "");
    let hadAttachedMarker = Boolean(opts.image_attached);
    if (displayText === "[image attached]") {
      displayText = "";
      hadAttachedMarker = true;
    } else if (displayText.endsWith("\n[image attached]")) {
      displayText = displayText.slice(0, -"\n[image attached]".length).trimEnd();
      hadAttachedMarker = true;
    }

    if (opts.image_preview_url) {
      const thumb = document.createElement("img");
      thumb.className = "me-thumb";
      thumb.src = opts.image_preview_url;
      thumb.alt = "Attached question image";
      div.appendChild(thumb);
    } else if (hadAttachedMarker) {
      const note = document.createElement("div");
      note.className = "me-img-note";
      note.textContent = "🖼️ [image attached]";
      div.appendChild(note);
    }

    if (displayText) {
      const txtEl = document.createElement("div");
      txtEl.textContent = displayText;
      div.appendChild(txtEl);
    }
  } else {
    const msgText = document.createElement("div");
    msgText.className = "msg-text";
    renderFormattedAnswer(msgText, text);
    div.appendChild(msgText);

    if (opts.diagram_svg) {
      const safeSvg = sanitizeSvgNode(opts.diagram_svg);
      if (safeSvg) {
        appendSvgVisualCard(div, safeSvg, {
          circuit_netlist: opts.circuit_netlist,
          circuit_title: opts.circuit_title,
        });
      }
    } else if (opts.mermaid_code) {
      appendMermaidCard(div, opts.mermaid_code);
    }

    if (opts.image_url) {
      const card = document.createElement("div");
      card.className = "visual-card";

      const img = document.createElement("img");
      img.alt = (opts.photo_meta && opts.photo_meta.title) || "Study illustration";
      card.appendChild(img);

      if (opts.photo_meta && typeof opts.photo_meta === "object") {
        const credit = document.createElement("div");
        credit.className = "wiki-credit";
        const pm = opts.photo_meta;

        const titleSpan = document.createElement("span");
        titleSpan.textContent = [pm.title, pm.credit ? `by ${pm.credit}` : ""].filter(Boolean).join(" • ");
        credit.appendChild(titleSpan);

        if (pm.license && pm.license_url && /^https?:\/\//i.test(pm.license_url)) {
          const licA = document.createElement("a");
          licA.href = pm.license_url;
          licA.target = "_blank";
          licA.rel = "noopener noreferrer";
          licA.textContent = pm.license;
          credit.appendChild(licA);
        } else if (pm.license) {
          const licSpan = document.createElement("span");
          licSpan.textContent = pm.license;
          credit.appendChild(licSpan);
        }

        if (pm.source_url && /^https?:\/\//i.test(pm.source_url)) {
          const srcA = document.createElement("a");
          srcA.href = pm.source_url;
          srcA.target = "_blank";
          srcA.rel = "noopener noreferrer";
          srcA.textContent = "Wikimedia Commons ↗";
          credit.appendChild(srcA);
        }

        card.appendChild(credit);
      }

      const dlRow = document.createElement("div");
      dlRow.className = "msg-actions";
      const dlLink = document.createElement("a");
      dlLink.className = "mini-btn";
      dlLink.download = "study-buddy-image.png";
      dlLink.textContent = opts.photo_meta ? "↗ Open / Download image" : "⬇ Download image";
      dlRow.appendChild(dlLink);
      card.appendChild(dlRow);
      div.appendChild(card);

      loadProtectedImage(opts.image_url, img, dlLink);
    } else if (opts.image_error) {
      const note = document.createElement("div");
      note.className = "img-note";
      note.textContent = "🖼️ " + opts.image_error;
      div.appendChild(note);
    }

    if (opts.used_search || (Array.isArray(opts.sources) && opts.sources.length) || opts.search_note) {
      const sm = document.createElement("div");
      sm.className = "search-meta";

      if (opts.used_search) {
        const badge = document.createElement("span");
        badge.className = "search-badge";
        badge.textContent = "🌐 Searched the web";
        sm.appendChild(badge);
      }

      if (Array.isArray(opts.sources) && opts.sources.length) {
        const sw = document.createElement("div");
        sw.className = "sources-wrap";
        for (const s of opts.sources) {
          const url = (s && s.url ? String(s.url) : "").trim();
          if (!/^https?:\/\//i.test(url)) continue;
          const a = document.createElement("a");
          a.className = "source-link";
          a.href = url;
          a.target = "_blank";
          a.rel = "noopener noreferrer";
          a.textContent = "🔗 " + ((s.title || url).trim());
          a.title = url;
          sw.appendChild(a);
        }
        if (sw.children.length) sm.appendChild(sw);
      }

      if (opts.search_note) {
        const sn = document.createElement("div");
        sn.className = "search-note";
        sn.textContent = opts.search_note;
        sm.appendChild(sn);
      }

      div.appendChild(sm);
    }

    const actions = document.createElement("div");
    actions.className = "msg-actions";
    const spkBtn = document.createElement("button");
    spkBtn.type = "button";
    spkBtn.className = "mini-btn";
    spkBtn.textContent = "🔊 Listen";
    spkBtn.title = "Play voice for this message";
    const speakPayload = (opts.speech || text || "").trim();
    const speakLang = opts.lang === "english" ? "english" : "tanglish";
    spkBtn.onclick = () => {
      unlockAudio();
      speakText(speakPayload, speakLang, sessionSeq, true);
    };
    actions.appendChild(spkBtn);
    div.appendChild(actions);
  }

  chat.appendChild(div);
  chat.scrollTop = chat.scrollHeight;
}

function addWelcome() {
  const welcome = "Hello! What can I help you with?";
  addBubble(welcome, "ai", { lang: "english", speech: welcome });
}

function updateLangBadge(lang) {
  langBadge.classList.remove("tanglish", "english");
  if (lang === "tanglish") {
    langBadge.textContent = "🗣️ Tanglish mode";
    langBadge.classList.add("tanglish");
  } else if (lang === "english") {
    langBadge.textContent = "🇬🇧 English mode";
    langBadge.classList.add("english");
  } else {
    langBadge.textContent = "Language: auto";
  }
}

function renderSidebar() {
  chatListEl.innerHTML = "";
  if (!chatsList.length) {
    const empty = document.createElement("div");
    empty.className = "sb-empty";
    empty.textContent = "No saved chats yet. Ask a doubt to start!";
    chatListEl.appendChild(empty);
    return;
  }

  for (const c of chatsList) {
    const item = document.createElement("div");
    item.className = "chat-item" + (c.id === currentChatId ? " active" : "");

    const titleSpan = document.createElement("span");
    titleSpan.className = "chat-item-title";
    titleSpan.textContent = c.title || "New chat";
    titleSpan.title = c.title || "New chat";

    const delBtn = document.createElement("button");
    delBtn.type = "button";
    delBtn.className = "chat-item-del";
    delBtn.textContent = "✕";
    delBtn.title = "Delete chat";
    delBtn.onclick = async (e) => {
      e.stopPropagation();
      await deleteChatById(c.id);
    };

    item.onclick = async () => {
      await selectChat(c.id);
      closeMobileSidebar();
    };

    item.appendChild(titleSpan);
    item.appendChild(delBtn);
    chatListEl.appendChild(item);
  }
}

function closePlusMenu() {
  if (plusMenu) plusMenu.hidden = true;
  if (plusMenuBtn) plusMenuBtn.setAttribute("aria-expanded", "false");
}

function clearPendingImage() {
  pendingImage = null;
  if (imgPreviewThumb) imgPreviewThumb.removeAttribute("src");
  if (imgPreviewInfo) imgPreviewInfo.textContent = "Image ready";
  if (imgPreviewWrap) imgPreviewWrap.hidden = true;
}

function resetActiveUI(showWelcomeBubble) {
  sessionSeq += 1;
  closePlusMenu();
  if (isRecording) {
    isRecording = false;
    micBtn.classList.remove("rec");
    try {
      if (mediaRecorder && mediaRecorder.state !== "inactive") mediaRecorder.stop();
    } catch (e) {}
    cleanupStream();
  }
  isBusy = false;
  clearPendingImage();
  stopSpeaking();
  clearError();
  history = [];
  chat.innerHTML = "";
  updateLangBadge(null);
  setState(null, "Ready");
  if (showWelcomeBubble) addWelcome();
}

async function selectChat(chatId) {
  if (!chatId) return;
  resetActiveUI(false);
  currentChatId = chatId;
  renderSidebar();

  try {
    const res = await authFetch(`/api/chats/${encodeURIComponent(chatId)}/messages`);
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      throw new Error(data.detail || "Could not load chat messages.");
    }
    const msgs = Array.isArray(data) ? data : (data.messages || []);
    if (!msgs.length) {
      addWelcome();
      return;
    }

    let lastLang = null;
    for (const m of msgs) {
      const role = m.role === "user" ? "user" : "assistant";
      const content = (m.content || "").trim();
      if (!content) continue;
      history.push({ role, content });
      if (m.lang === "tanglish" || m.lang === "english") {
        lastLang = m.lang;
      }
      const vmeta = (m.visual_meta && typeof m.visual_meta === "object") ? m.visual_meta : {};
      addBubble(content, role === "user" ? "me" : "ai", {
        lang: m.lang || "tanglish",
        speech: m.speech || content,
        diagram_svg: m.diagram_svg || null,
        circuit_netlist: Array.isArray(vmeta.circuit_netlist) ? vmeta.circuit_netlist : [],
        circuit_title: vmeta.circuit_title || null,
        mermaid_code: vmeta.mermaid_code || null,
        image_url: m.image_url || null,
        photo_meta: vmeta.photo_meta || null,
        used_search: Boolean(vmeta.used_search),
        sources: Array.isArray(vmeta.sources) ? vmeta.sources : [],
      });
    }
    updateLangBadge(lastLang);
  } catch (err) {
    if (B.classList.contains("run")) {
      addWelcome();
      showError(err.message || "Failed to load chat history.");
    }
  }
}

async function loadInitialChats() {
  try {
    const res = await authFetch("/api/chats");
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      throw new Error(data.detail || "Could not load chats.");
    }
    chatsList = Array.isArray(data) ? data : (data.chats || []);
    if (chatsList.length > 0) {
      await selectChat(chatsList[0].id);
    } else {
      currentChatId = null;
      renderSidebar();
      if (!chat.children.length) addWelcome();
    }
  } catch (err) {
    if (B.classList.contains("run")) {
      currentChatId = null;
      chatsList = [];
      renderSidebar();
      if (!chat.children.length) addWelcome();
      showError(err.message || "Could not reach chat database.");
    }
  }
}

async function createNewChat() {
  clearError();
  resetActiveUI(true);
  try {
    const res = await authFetch("/api/chats", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ title: "New chat" }),
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      throw new Error(data.detail || "Could not create new chat.");
    }
    chatsList.unshift(data);
    currentChatId = data.id;
    renderSidebar();
    closeMobileSidebar();
  } catch (err) {
    currentChatId = null;
    renderSidebar();
    showError(err.message || "Failed to create new chat.");
  }
}

async function deleteChatById(chatId) {
  if (!chatId) return;
  const deletingActive = chatId === currentChatId;
  if (deletingActive) {
    resetActiveUI(false);
  }

  try {
    const res = await authFetch(`/api/chats/${encodeURIComponent(chatId)}`, {
      method: "DELETE",
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      throw new Error(data.detail || "Could not delete chat.");
    }
    chatsList = chatsList.filter((c) => c.id !== chatId);
    if (deletingActive) {
      currentChatId = null;
      if (chatsList.length > 0) {
        await selectChat(chatsList[0].id);
      } else {
        renderSidebar();
        addWelcome();
      }
    } else {
      renderSidebar();
    }
  } catch (err) {
    if (deletingActive && !chat.children.length) addWelcome();
    showError(err.message || "Failed to delete chat.");
  }
}

function stopSpeaking() {
  if (speakAbort) {
    speakAbort.abort();
    speakAbort = null;
  }
  try {
    player.pause();
    player.removeAttribute("src");
    player.load();
  } catch (e) {}
  if (currentAudioUrl) {
    URL.revokeObjectURL(currentAudioUrl);
    currentAudioUrl = null;
  }
  if (B.classList.contains("speaking")) {
    setState(null, "Ready");
  }
}

function unlockAudio() {
  if (!voiceOn) return;
  try {
    if (player.paused && !player.src) {
      player.muted = true;
      const p = player.play();
      if (p && p.then) {
        p.then(() => {
          player.pause();
          player.muted = false;
        }).catch(() => {
          player.muted = false;
        });
      } else {
        player.muted = false;
      }
    }
  } catch (e) {
    player.muted = false;
  }
}

async function speakText(text, lang, seq, forcePlay = false) {
  if ((!voiceOn && !forcePlay) || !text) {
    if (seq === sessionSeq) setState(null, "Ready");
    return;
  }

  stopSpeaking();
  const controller = new AbortController();
  speakAbort = controller;

  try {
    const res = await authFetch("/api/speak", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        text,
        lang,
        ta_voice: taVoiceSel.value || "pallavi",
      }),
      signal: controller.signal,
    });

    if (!res.ok) {
      const errData = await res.json().catch(() => ({}));
      throw new Error(errData.detail || "Voice generation failed.");
    }

    const mp3Blob = await res.blob();
    if (seq !== sessionSeq || (!voiceOn && !forcePlay)) return;

    currentAudioUrl = URL.createObjectURL(mp3Blob);
    player.src = currentAudioUrl;
    player.muted = false;

    player.onplay = () => {
      if (seq === sessionSeq) setState("speaking", "Speaking...");
    };
    player.onended = () => {
      if (currentAudioUrl) {
        URL.revokeObjectURL(currentAudioUrl);
        currentAudioUrl = null;
      }
      if (seq === sessionSeq) setState(null, "Ready");
    };
    player.onerror = () => {
      if (currentAudioUrl) {
        URL.revokeObjectURL(currentAudioUrl);
        currentAudioUrl = null;
      }
      if (seq === sessionSeq) setState(null, "Ready");
    };

    setState("speaking", "Speaking...");
    await player.play();
  } catch (err) {
    if (err.name === "AbortError") return;
    if (seq === sessionSeq) {
      setState(null, "Ready");
      showError(err.message || "Voice playback failed, please read the reply above.");
    }
  } finally {
    if (speakAbort === controller) speakAbort = null;
  }
}

function upsertChatInSidebar(chatId, title) {
  const existing = chatsList.find((c) => c.id === chatId);
  if (existing) {
    existing.title = title || existing.title || "New chat";
  } else {
    chatsList.unshift({
      id: chatId,
      title: title || "New chat",
      created_at: new Date().toISOString(),
    });
  }
  renderSidebar();
}

function loadImageElement(srcUrl) {
  return new Promise((resolve, reject) => {
    const img = new Image();
    img.onload = () => resolve(img);
    img.onerror = () => reject(new Error("Could not read image."));
    img.src = srcUrl;
  });
}

function canvasToBlob(canvas, type, quality) {
  return new Promise((resolve) => {
    canvas.toBlob((blob) => resolve(blob), type, quality);
  });
}

function blobToDataUrl(blob) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result || ""));
    reader.onerror = () => reject(new Error("Could not encode image."));
    reader.readAsDataURL(blob);
  });
}

async function preparePendingImageFile(fileOrBlob, label = "Image") {
  if (!fileOrBlob) return;
  const mime = (fileOrBlob.type || "").toLowerCase();
  const allowed = new Set(["image/png", "image/jpeg", "image/jpg", "image/webp"]);
  if (mime && !allowed.has(mime)) {
    showError("Please choose a PNG, JPG, or WEBP image.");
    return;
  }
  if (fileOrBlob.size > 25000000) {
    showError("That image file is too large to process in the browser.");
    return;
  }

  clearError();
  const objUrl = URL.createObjectURL(fileOrBlob);
  try {
    const img = await loadImageElement(objUrl);
    let targetW = img.naturalWidth || img.width || 1;
    let targetH = img.naturalHeight || img.height || 1;
    const scale = Math.min(1, MAX_IMG_DIMENSION / Math.max(targetW, targetH));
    targetW = Math.max(1, Math.round(targetW * scale));
    targetH = Math.max(1, Math.round(targetH * scale));

    let blob = null;
    for (const dimScale of [1, 0.75]) {
      const cw = Math.max(1, Math.round(targetW * dimScale));
      const ch = Math.max(1, Math.round(targetH * dimScale));
      const canvas = document.createElement("canvas");
      canvas.width = cw;
      canvas.height = ch;
      const ctx = canvas.getContext("2d");
      ctx.fillStyle = "#ffffff";
      ctx.fillRect(0, 0, cw, ch);
      ctx.drawImage(img, 0, 0, cw, ch);

      for (const quality of [0.88, 0.76, 0.64, 0.52]) {
        const candidate = await canvasToBlob(canvas, "image/jpeg", quality);
        if (candidate && candidate.size <= MAX_IMG_UPLOAD_BYTES) {
          blob = candidate;
          break;
        }
        if (candidate && !blob) blob = candidate;
      }
      if (blob && blob.size <= MAX_IMG_UPLOAD_BYTES) break;
    }

    if (!blob || blob.size > MAX_IMG_UPLOAD_BYTES) {
      showError("Image stays over 2 MB after compression. Please upload a smaller image.");
      return;
    }

    const dataUrl = await blobToDataUrl(blob);
    const commaIdx = dataUrl.indexOf(",");
    const base64 = commaIdx >= 0 ? dataUrl.slice(commaIdx + 1) : dataUrl;
    const kb = Math.max(1, Math.round(blob.size / 1024));

    pendingImage = {
      base64,
      mime: "image/jpeg",
      dataUrl,
      name: label || "Image",
      bytes: blob.size,
    };
    imgPreviewThumb.src = dataUrl;
    imgPreviewInfo.textContent = `${pendingImage.name} (${kb} KB)`;
    imgPreviewWrap.hidden = false;
    inp.focus();
  } catch (err) {
    showError((err && err.message) || "Could not process that image. Please try PNG or JPG.");
  } finally {
    URL.revokeObjectURL(objUrl);
  }
}

async function desktopCaptureToBlob(captured) {
  if (!captured) return null;
  if (captured instanceof Blob) return captured;
  if (typeof captured === "string") {
    const dataUri = captured.startsWith("data:") ? captured : `data:image/png;base64,${captured}`;
    return (await fetch(dataUri)).blob();
  }
  if (captured instanceof Uint8Array || captured instanceof ArrayBuffer) {
    return new Blob([captured], { type: "image/png" });
  }
  if (typeof captured === "object") {
    if (captured.dataUrl || captured.data_url) {
      return (await fetch(captured.dataUrl || captured.data_url)).blob();
    }
    if (captured.base64) {
      const mime = captured.mimeType || captured.mime || "image/png";
      return (await fetch(`data:${mime};base64,${captured.base64}`)).blob();
    }
    if (captured.bytes) {
      return new Blob([captured.bytes], { type: captured.mimeType || "image/png" });
    }
  }
  return null;
}

let queuedDesktopScreenshot = null;

async function attachDesktopScreenshotData(captured) {
  const blob = await desktopCaptureToBlob(captured);
  if (!blob) {
    showError("Desktop screenshot returned an empty image.");
    return;
  }
  await preparePendingImageFile(blob, "Desktop screenshot");
}

window.__flushQueuedDesktopScreenshot = async () => {
  if (!queuedDesktopScreenshot) return;
  const payload = queuedDesktopScreenshot;
  queuedDesktopScreenshot = null;
  await attachDesktopScreenshotData(payload);
};

async function captureDesktopOrBrowserScreen() {
  if (isBusy || isRecording) return;
  clearError();

  if (window.studyBuddyDesktop && typeof window.studyBuddyDesktop.captureScreen === "function") {
    try {
      const captured = await window.studyBuddyDesktop.captureScreen();
      if (!captured) return;
      await attachDesktopScreenshotData(captured);
    } catch (err) {
      showError("Could not capture desktop screenshot.");
    }
    return;
  }

  if (!navigator.mediaDevices || typeof navigator.mediaDevices.getDisplayMedia !== "function") {
    showError("Screen capture is not supported in this browser. Try uploading or pasting an image instead.");
    return;
  }

  let stream = null;
  try {
    stream = await navigator.mediaDevices.getDisplayMedia({
      video: { cursor: "always" },
      audio: false,
    });
    const video = document.createElement("video");
    video.muted = true;
    video.playsInline = true;
    video.srcObject = stream;

    await new Promise((resolve, reject) => {
      video.onloadedmetadata = () => resolve();
      video.onerror = () => reject(new Error("Could not read shared screen."));
    });
    await video.play();
    await new Promise((resolve) => requestAnimationFrame(() => setTimeout(resolve, 80)));

    const vw = video.videoWidth || 1280;
    const vh = video.videoHeight || 720;
    const canvas = document.createElement("canvas");
    canvas.width = vw;
    canvas.height = vh;
    canvas.getContext("2d").drawImage(video, 0, 0, vw, vh);

    const blob = await canvasToBlob(canvas, "image/jpeg", 0.9);
    if (!blob) throw new Error("Failed to grab screenshot frame.");
    await preparePendingImageFile(blob, "Screenshot");
  } catch (err) {
    if (err && (err.name === "NotAllowedError" || err.name === "AbortError")) {
      showError("Screenshot cancelled or permission not granted.");
    } else {
      showError("Could not take screenshot right now. Please upload or paste an image.");
    }
  } finally {
    if (stream) {
      stream.getTracks().forEach((t) => {
        try { t.stop(); } catch (e) {}
      });
    }
  }
}

async function ask(rawText, inputMode = "text") {
  const question = (rawText || "").trim();
  const attachment = pendingImage;
  if ((!question && !attachment) || isBusy || isRecording) return;

  clearError();
  stopSpeaking();
  if (inputMode === "voice") unlockAudio();

  const seq = sessionSeq;
  isBusy = true;
  inp.value = "";
  clearPendingImage();

  const userDisplay = question || "";
  const dbUserText = attachment
    ? (userDisplay ? `${userDisplay}\n[image attached]` : "[image attached]")
    : userDisplay;

  addBubble(userDisplay, "me", {
    image_preview_url: attachment ? attachment.dataUrl : null,
    image_attached: Boolean(attachment),
  });
  history.push({ role: "user", content: dbUserText });

  const requestMessages = [
    ...history.slice(0, -1),
    { role: "user", content: userDisplay },
  ];

  setState("thinking", attachment ? "Analyzing image..." : "Thinking...");

  try {
    const res = await authFetch("/api/chat", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        chat_id: currentChatId,
        input_mode: inputMode,
        use_search: searchOn,
        messages: requestMessages,
        image_base64: attachment ? attachment.base64 : null,
        image_mime: attachment ? attachment.mime : null,
      }),
    });

    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      throw new Error(data.detail || "AI server error. Please try again.");
    }

    if (seq !== sessionSeq) return;

    const lang = data.lang === "english" ? "english" : "tanglish";
    const answer = (data.answer || "").trim();
    const speech = (data.speech || answer).trim();
    if (!answer) throw new Error("Empty reply from AI.");

    if (data.chat_id) {
      currentChatId = data.chat_id;
      upsertChatInSidebar(data.chat_id, data.title);
    }

    updateLangBadge(lang);
    addBubble(answer, "ai", {
      lang,
      speech,
      diagram_svg: data.diagram_svg || null,
      circuit_netlist: Array.isArray(data.circuit_netlist) ? data.circuit_netlist : [],
      circuit_title: data.circuit_title || null,
      mermaid_code: data.mermaid_code || null,
      image_url: data.image_url || null,
      image_error: data.image_error || null,
      photo_meta: data.photo_meta || null,
      used_search: Boolean(data.used_search),
      sources: Array.isArray(data.sources) ? data.sources : [],
      search_note: data.search_note || null,
    });
    history.push({ role: "assistant", content: answer });

    isBusy = false;
    if (inputMode === "voice" && voiceOn) {
      await speakText(speech, lang, seq, false);
    } else {
      setState(null, "Ready");
    }
  } catch (err) {
    if (seq === sessionSeq) {
      if (history.length && history[history.length - 1].role === "user") {
        history.pop();
      }
      setState(null, "Ready");
      showError(err.message || "Could not reach AI. Check your connection or API keys.");
    }
  } finally {
    isBusy = false;
  }
}

function pickSupportedMime() {
  if (typeof MediaRecorder === "undefined") return "";
  const candidates = [
    "audio/webm;codecs=opus",
    "audio/webm",
    "audio/ogg;codecs=opus",
    "audio/mp4",
  ];
  for (const mime of candidates) {
    if (MediaRecorder.isTypeSupported(mime)) return mime;
  }
  return "";
}

function extFromMime(mime) {
  if (!mime) return "webm";
  if (mime.includes("ogg")) return "ogg";
  if (mime.includes("mp4")) return "mp4";
  return "webm";
}

function clearRecordingTimer() {
  if (recTimerId) {
    clearInterval(recTimerId);
    recTimerId = null;
  }
}

function cleanupStream() {
  clearRecordingTimer();
  if (mediaStream) {
    mediaStream.getTracks().forEach((t) => t.stop());
    mediaStream = null;
  }
}

async function startRecording() {
  if (isBusy) return;
  clearError();
  stopSpeaking();
  unlockAudio();

  if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia || typeof MediaRecorder === "undefined") {
    showError("Mic is not supported in this browser. Please type your doubt below.");
    return;
  }

  try {
    mediaStream = await navigator.mediaDevices.getUserMedia({ audio: true });
    const mime = pickSupportedMime();
    mediaRecorder = mime
      ? new MediaRecorder(mediaStream, { mimeType: mime })
      : new MediaRecorder(mediaStream);

    audioChunks = [];
    const seq = sessionSeq;

    mediaRecorder.ondataavailable = (e) => {
      if (e.data && e.data.size > 0) audioChunks.push(e.data);
    };

    mediaRecorder.onerror = () => {
      isRecording = false;
      micBtn.classList.remove("rec");
      cleanupStream();
      setState(null, "Ready");
      showError("Mic recording error. Please try again or type below.");
    };

    mediaRecorder.onstop = async () => {
      clearRecordingTimer();
      isRecording = false;
      micBtn.classList.remove("rec");
      const usedMime = (mediaRecorder && mediaRecorder.mimeType) || mime || "audio/webm";
      cleanupStream();

      if (seq !== sessionSeq) return;

      const blob = new Blob(audioChunks, { type: usedMime });
      audioChunks = [];

      if (blob.size < 400) {
        setState(null, "Ready");
        showError("Recording was too short. Hold or speak clearly, then tap mic again.");
        return;
      }

      if (blob.size > MAX_UPLOAD_BYTES) {
        setState(null, "Ready");
        showError("Recording is too large to upload (limit 30s / ~4 MB). Please record a shorter clip.");
        return;
      }

      isBusy = true;
      setState("thinking", "Thinking...");

      try {
        const form = new FormData();
        form.append("file", blob, "recording." + extFromMime(usedMime));
        const res = await authFetch("/api/transcribe", { method: "POST", body: form });
        const data = await res.json().catch(() => ({}));
        if (!res.ok) {
          if (res.status === 413 && !data.detail) {
            throw new Error("Voice recording is too large to upload. Keep recordings under 30 seconds.");
          }
          throw new Error(data.detail || "Could not upload or transcribe voice. Please try a shorter clip or type below.");
        }
        const transcript = (data.text || "").trim();
        isBusy = false;
        if (!transcript) {
          setState(null, "Ready");
          showError("Could not catch any words. Please speak again or type below.");
          return;
        }
        await ask(transcript, "voice");
      } catch (err) {
        isBusy = false;
        if (seq === sessionSeq) {
          setState(null, "Ready");
          const msg = (err && err.message) ? err.message : "";
          showError(
            msg && !/failed to fetch/i.test(msg)
              ? msg
              : "Could not upload voice recording. Please check your connection or type your question."
          );
        }
      }
    };

    mediaRecorder.start(250);
    recSecondsLeft = MAX_RECORDING_SECONDS;
    isRecording = true;
    micBtn.classList.add("rec");
    setState("listening", `Listening... ${recSecondsLeft}s`);
    clearRecordingTimer();
    recTimerId = setInterval(() => {
      if (!isRecording) {
        clearRecordingTimer();
        return;
      }
      recSecondsLeft -= 1;
      if (recSecondsLeft <= 0) {
        clearRecordingTimer();
        setState("thinking", "Max 30s reached — uploading...");
        stopRecording();
      } else {
        setState("listening", `Listening... ${recSecondsLeft}s`);
      }
    }, 1000);
  } catch (err) {
    cleanupStream();
    isRecording = false;
    micBtn.classList.remove("rec");
    setState(null, "Ready");
    if (err && (err.name === "NotAllowedError" || err.name === "PermissionDeniedError")) {
      showError("Microphone permission blocked. Allow mic access or type your doubt below.");
    } else if (err && err.name === "NotFoundError") {
      showError("No microphone found. Please connect a mic or type below.");
    } else {
      showError("Could not start microphone. Please type your doubt below.");
    }
  }
}

function stopRecording() {
  clearRecordingTimer();
  if (mediaRecorder && mediaRecorder.state !== "inactive") {
    mediaRecorder.stop();
  }
}

$("start").onclick = async () => {
  unlockAudio();
  authSession = authSession || loadSavedSession();
  const hasValid = authSession && (await refreshSessionIfNeeded(false));
  if (hasValid) {
    await enterAppAfterLogin();
  } else {
    showAuthScreen();
    window.history.pushState({ screen: "auth" }, "", "#login");
  }
};

sendBtn.onclick = () => ask(inp.value, "text");
inp.onkeydown = (e) => {
  if (e.key === "Enter") ask(inp.value, "text");
};

if (plusMenuBtn && plusMenu) {
  plusMenuBtn.onclick = (e) => {
    e.stopPropagation();
    if (isBusy || isRecording) return;
    const willOpen = Boolean(plusMenu.hidden);
    plusMenu.hidden = !willOpen;
    plusMenuBtn.setAttribute("aria-expanded", String(willOpen));
  };
  document.addEventListener("click", (e) => {
    if (plusMenu && !plusMenu.hidden && plusWrap && !plusWrap.contains(e.target)) {
      closePlusMenu();
    }
  });
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && plusMenu && !plusMenu.hidden) {
      closePlusMenu();
    }
  });
}

if (uploadImgBtn && imgInput) {
  uploadImgBtn.onclick = () => {
    closePlusMenu();
    if (isBusy || isRecording) return;
    imgInput.click();
  };
  imgInput.onchange = async (e) => {
    const file = e.target && e.target.files && e.target.files[0];
    imgInput.value = "";
    if (file) await preparePendingImageFile(file, file.name);
  };
}

if (shotBtn) {
  shotBtn.onclick = () => {
    closePlusMenu();
    captureDesktopOrBrowserScreen();
  };
}

if (window.studyBuddyDesktop && typeof window.studyBuddyDesktop.onScreenshotCaptured === "function") {
  window.studyBuddyDesktop.onScreenshotCaptured(async (dataUrl) => {
    if (!dataUrl) return;
    if (B.classList.contains("run")) {
      await attachDesktopScreenshotData(dataUrl);
      return;
    }
    queuedDesktopScreenshot = dataUrl;
    authSession = authSession || loadSavedSession();
    const hasValid = authSession && (await refreshSessionIfNeeded(false));
    if (hasValid) {
      await enterAppAfterLogin();
    } else {
      showAuthScreen("Log in to attach your screenshot.");
      if (window.location.hash !== "#login") {
        window.history.pushState({ screen: "auth" }, "", "#login");
      }
    }
  });
}

if (clearImgBtn) {
  clearImgBtn.onclick = () => clearPendingImage();
}

document.addEventListener("paste", async (e) => {
  if (!B.classList.contains("run") || isBusy || isRecording) return;
  const items = e.clipboardData && e.clipboardData.items;
  if (!items) return;
  for (const item of items) {
    if (item.type && item.type.startsWith("image/")) {
      const file = item.getAsFile();
      if (file) {
        e.preventDefault();
        await preparePendingImageFile(file, "Pasted image");
        break;
      }
    }
  }
});

if (chat) {
  let dragDepth = 0;
  const hasFileDrag = (e) =>
    e.dataTransfer && Array.from(e.dataTransfer.types || []).includes("Files");

  chat.addEventListener("dragenter", (e) => {
    if (!B.classList.contains("run") || !hasFileDrag(e)) return;
    e.preventDefault();
    dragDepth += 1;
    chat.classList.add("drag-over");
  });
  chat.addEventListener("dragover", (e) => {
    if (!B.classList.contains("run") || !hasFileDrag(e)) return;
    e.preventDefault();
    e.dataTransfer.dropEffect = "copy";
    chat.classList.add("drag-over");
  });
  chat.addEventListener("dragleave", () => {
    dragDepth = Math.max(0, dragDepth - 1);
    if (dragDepth === 0) chat.classList.remove("drag-over");
  });
  chat.addEventListener("drop", async (e) => {
    dragDepth = 0;
    chat.classList.remove("drag-over");
    if (!B.classList.contains("run")) return;
    const files = e.dataTransfer && e.dataTransfer.files;
    if (!files || !files.length) return;
    e.preventDefault();
    const imgFile = Array.from(files).find((f) =>
      f.type ? f.type.startsWith("image/") : /\.(png|jpe?g|webp)$/i.test(f.name || "")
    );
    if (!imgFile) {
      showError("Please drop a PNG, JPG, or WEBP image file.");
      return;
    }
    await preparePendingImageFile(imgFile, imgFile.name || "Dropped image");
  });
}

micBtn.onclick = () => {
  if (isRecording) {
    stopRecording();
  } else {
    startRecording();
  }
};

function syncSearchButton() {
  searchToggle.textContent = searchOn ? "🌐 Search ON" : "🌐 Search OFF";
  searchToggle.classList.toggle("search-off", !searchOn);
}
syncSearchButton();

searchToggle.onclick = () => {
  searchOn = !searchOn;
  localStorage.setItem("studyBuddySearchOn", String(searchOn));
  syncSearchButton();
};

vtBtn.onclick = () => {
  voiceOn = !voiceOn;
  vtBtn.textContent = voiceOn ? "🔊 ON" : "🔇 OFF";
  if (!voiceOn) stopSpeaking();
};

stopBtn.onclick = () => {
  stopSpeaking();
  if (!isBusy && !isRecording) setState(null, "Ready");
};

newChatBtn.onclick = () => createNewChat();

clearBtn.onclick = async () => {
  if (currentChatId) {
    await deleteChatById(currentChatId);
  } else {
    resetActiveUI(true);
  }
};

for (let i = 0; i < 22; i++) {
  const d = document.createElement("span");
  d.className = "dot";
  d.style.left = Math.random() * 100 + "%";
  d.style.top = (60 + Math.random() * 50) + "%";
  d.style.animationDuration = (10 + Math.random() * 14) + "s";
  d.style.animationDelay = (-Math.random() * 20) + "s";
  document.querySelector(".bg").appendChild(d);
}

async function handleRecoveryReturn() {
  const hashRaw = window.location.hash.startsWith("#") ? window.location.hash.slice(1) : "";
  const hashParams = new URLSearchParams(hashRaw);
  const queryParams = new URLSearchParams(window.location.search);

  const errDesc = hashParams.get("error_description") || queryParams.get("error_description");
  if (errDesc) {
    window.history.replaceState({ screen: "auth" }, "", "/#login");
    setAuthMode("login", true);
    showAuthScreen(errDesc);
    return true;
  }

  const hashType = hashParams.get("type");
  const accessToken = hashParams.get("access_token");
  if (hashType === "recovery" && accessToken) {
    recoverySession = {
      access_token: accessToken,
      refresh_token: hashParams.get("refresh_token") || "",
      expires_in: Number(hashParams.get("expires_in") || 3600),
      user: null,
    };
    window.history.replaceState({ screen: "auth" }, "", "/#reset");
    setAuthMode("reset");
    showAuthScreen();
    return true;
  }

  const tokenHash = queryParams.get("token_hash");
  const queryType = queryParams.get("type");
  if (tokenHash && queryType === "recovery") {
    try {
      const res = await supabaseAuthFetch("/api/auth/verify", "/verify", {
        method: "POST",
        body: { token_hash: tokenHash, type: "recovery" },
      });
      const data = await res.json().catch(() => ({}));
      window.history.replaceState({ screen: "auth" }, "", "/#reset");
      if (!res.ok || !data.access_token) {
        setAuthMode("login", true);
        showAuthScreen(data.msg || data.error_description || "Password reset link is invalid or expired.");
        return true;
      }
      recoverySession = data;
      setAuthMode("reset");
      showAuthScreen();
      return true;
    } catch (e) {
      window.history.replaceState({ screen: "auth" }, "", "/#login");
      setAuthMode("login", true);
      showAuthScreen("Could not verify password reset link. Please request a new one.");
      return true;
    }
  }
  return false;
}

(async function init() {
  authSession = loadSavedSession();
  syncLoggedInUI();
  try {
    await ensureAuthConfig();
  } catch (e) {}
  const handledRecovery = await handleRecoveryReturn();
  if (!handledRecovery && authSession) {
    await refreshSessionIfNeeded(false);
    syncLoggedInUI();
  }
})();
