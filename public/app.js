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
  const w = (vb && vb.width) ? vb.width : (parseFloat(svgEl.getAttribute("width")) || 620);
  const h = (vb && vb.height) ? vb.height : (parseFloat(svgEl.getAttribute("height")) || 320);
  clone.setAttribute("width", String(w));
  clone.setAttribute("height", String(h));

  const xml = new XMLSerializer().serializeToString(clone);
  const dataUrl = "data:image/svg+xml;charset=utf-8," + encodeURIComponent(xml);
  const img = new Image();
  img.onload = () => {
    const scale = 2;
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
  try {
    const res = await authFetch(url);
    if (!res.ok) return;
    const blob = await res.blob();
    const objUrl = URL.createObjectURL(blob);
    imgEl.src = objUrl;
    dlLink.href = objUrl;
  } catch (e) {}
}

function addBubble(text, cls, opts = {}) {
  const div = document.createElement("div");
  div.className = "m " + cls;

  if (cls === "me") {
    div.textContent = text;
  } else {
    const msgText = document.createElement("div");
    msgText.className = "msg-text";
    msgText.textContent = text;
    div.appendChild(msgText);

    if (opts.diagram_svg) {
      const safeSvg = sanitizeSvgNode(opts.diagram_svg);
      if (safeSvg) {
        const card = document.createElement("div");
        card.className = "visual-card";

        const wrap = document.createElement("div");
        wrap.className = "svg-wrap";
        wrap.appendChild(safeSvg);
        card.appendChild(wrap);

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
        div.appendChild(card);
      }
    }

    if (opts.image_url) {
      const card = document.createElement("div");
      card.className = "visual-card";

      const img = document.createElement("img");
      img.alt = "Study illustration";
      card.appendChild(img);

      const dlRow = document.createElement("div");
      dlRow.className = "msg-actions";
      const dlLink = document.createElement("a");
      dlLink.className = "mini-btn";
      dlLink.download = "study-buddy-image.png";
      dlLink.textContent = "⬇ Download image";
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

function resetActiveUI(showWelcomeBubble) {
  sessionSeq += 1;
  if (isRecording) {
    isRecording = false;
    micBtn.classList.remove("rec");
    try {
      if (mediaRecorder && mediaRecorder.state !== "inactive") mediaRecorder.stop();
    } catch (e) {}
    cleanupStream();
  }
  isBusy = false;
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
      addBubble(content, role === "user" ? "me" : "ai", {
        lang: m.lang || "tanglish",
        speech: m.speech || content,
        diagram_svg: m.diagram_svg || null,
        image_url: m.image_url || null,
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

async function ask(rawText, inputMode = "text") {
  const question = (rawText || "").trim();
  if (!question || isBusy || isRecording) return;

  clearError();
  stopSpeaking();
  if (inputMode === "voice") unlockAudio();

  const seq = sessionSeq;
  isBusy = true;
  inp.value = "";
  addBubble(question, "me");
  history.push({ role: "user", content: question });
  setState("thinking", "Thinking...");

  try {
    const res = await authFetch("/api/chat", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        chat_id: currentChatId,
        input_mode: inputMode,
        use_search: searchOn,
        messages: history,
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
      image_url: data.image_url || null,
      image_error: data.image_error || null,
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
      const cfg = await ensureAuthConfig();
      const res = await fetch(`${cfg.supabase_url}/auth/v1/verify`, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          apikey: cfg.supabase_publishable_key,
        },
        body: JSON.stringify({ token_hash: tokenHash, type: "recovery" }),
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
