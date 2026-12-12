const state = {
  authMode: "login", // "login" or "register"
  username: null,
  token: null,
  protocol: "WS-JSON", // "WS-JSON" (Protocol A) or "HTTP-CUSTOM" (Protocol B)
  users: [],
  groups: [], // [{ name: "team", members: ["alice", "bob"] }]
  activeChat: null, // { type: "direct" | "group", id: "<username or group name>", title: "..." }
  messagesByChat: {}, // key -> array of message objects sorted by seq_id
  unreadByChat: {}, // key -> count
  seenClientMsgIds: new Set(),
  lastSeqId: 0,
  ws: null,
  wsReconnectTimer: null,
  wsWatchdogTimer: null,
  wsLastActivity: 0,
  pollAbort: null,
  pollTimer: null,
  pollingActive: false,
  rosterTimer: null,
};

// -------------------- DOM ELEMENTS --------------------
const authScreen = document.getElementById("auth-screen");
const chatScreen = document.getElementById("chat-screen");
const tabLogin = document.getElementById("tab-login");
const tabRegister = document.getElementById("tab-register");
const authForm = document.getElementById("auth-form");
const authSubmitBtn = document.getElementById("auth-submit-btn");
const authError = document.getElementById("auth-error");
const usernameInput = document.getElementById("username-input");
const passwordInput = document.getElementById("password-input");

const meLabel = document.getElementById("me-label");
const statusBadge = document.getElementById("status-badge");
const protocolSelect = document.getElementById("protocol-select");
const logoutBtn = document.getElementById("logout-btn");
const toggleSidebarBtn = document.getElementById("toggle-sidebar-btn");
const sidebar = document.getElementById("sidebar");
const usersList = document.getElementById("users-list");
const groupsList = document.getElementById("groups-list");
const refreshUsersBtn = document.getElementById("refresh-users-btn");
const chatHeader = document.getElementById("chat-header");
const messagesBox = document.getElementById("messages-box");
const messageForm = document.getElementById("message-form");
const messageInput = document.getElementById("message-input");

const groupModal = document.getElementById("group-modal");
const openGroupModalBtn = document.getElementById("open-group-modal-btn");
const cancelGroupBtn = document.getElementById("cancel-group-btn");
const groupForm = document.getElementById("group-form");
const groupNameInput = document.getElementById("group-name-input");
const groupMembersCheckboxes = document.getElementById("group-members-checkboxes");
const groupError = document.getElementById("group-error");

// -------------------- HELPERS --------------------
function makeMsgId() {
  if (window.crypto && crypto.randomUUID) return crypto.randomUUID();
  return `${Date.now()}-${Math.random().toString(16).slice(2)}`;
}

function authHeaders(extra = {}) {
  return {
    Authorization: `Bearer ${state.token}`,
    ...extra,
  };
}

function getChatKeyForMessage(msg) {
  if (msg.chat_type === "group") {
    return `group:${msg.recipient}`;
  }
  const peer = msg.sender === state.username ? msg.recipient : msg.sender;
  return `direct:${peer}`;
}

function setStatus(online, label) {
  statusBadge.textContent = label || (online ? "Connected" : "Reconnecting...");
  statusBadge.className = `status-badge ${online ? "online" : "offline"}`;
}

// -------------------- PROTOCOL B: CSEN/1.0 ENCODER & DECODER --------------------
const utf8Encoder = new TextEncoder();
const utf8Decoder = new TextDecoder("utf-8");

/**
 * Encode one CSEN/1.0 frame matching protocols/http_protocol_b.py:
 *   CSEN/1.0\n
 *   KEY:value\n
 *   BODY-LEN:<utf8 byte length>\n
 *   \n
 *   <raw utf-8 body bytes>
 */
function encodeCsenFrame(msg) {
  const bodyBytes = utf8Encoder.encode(msg.body || "");
  const lines = ["CSEN/1.0"];
  for (const [k, v] of Object.entries(msg)) {
    if (k === "body" || v === null || v === undefined) continue;
    const headerName = k.toUpperCase().replace(/_/g, "-");
    const cleanVal = String(v).replace(/[\r\n]/g, "");
    lines.push(`${headerName}:${cleanVal}`);
  }
  lines.push(`BODY-LEN:${bodyBytes.length}`);
  const headBytes = utf8Encoder.encode(lines.join("\n") + "\n\n");
  const combined = new Uint8Array(headBytes.length + bodyBytes.length);
  combined.set(headBytes, 0);
  combined.set(bodyBytes, headBytes.length);
  return combined;
}

function findDoubleNewline(bytes, start) {
  for (let i = start; i < bytes.length - 1; i++) {
    if (bytes[i] === 10 && bytes[i + 1] === 10) return i;
  }
  return -1;
}

/**
 * Decode 0 or more concatenated CSEN/1.0 frames from an ArrayBuffer.
 */
function decodeCsenFrames(arrayBuffer) {
  const raw = new Uint8Array(arrayBuffer);
  const frames = [];
  let offset = 0;

  while (offset < raw.length) {
    const sep = findDoubleNewline(raw, offset);
    if (sep === -1) break;
    const headText = utf8Decoder.decode(raw.slice(offset, sep));
    const lines = headText.split("\n");
    if (lines[0] !== "CSEN/1.0") break;

    const msg = {};
    for (const line of lines.slice(1)) {
      const idx = line.indexOf(":");
      if (idx === -1) continue;
      const key = line.slice(0, idx).toLowerCase().replace(/-/g, "_");
      msg[key] = line.slice(idx + 1);
    }

    const bodyLen = parseInt(msg.body_len || "0", 10);
    delete msg.body_len;
    const bodyStart = sep + 2;
    const bodyEnd = bodyStart + bodyLen;
    if (Number.isNaN(bodyLen) || bodyLen < 0 || bodyEnd > raw.length) break;

    if (msg.type === "CHAT") {
      msg.body = utf8Decoder.decode(raw.slice(bodyStart, bodyEnd));
    }
    if (msg.seq_id !== undefined) msg.seq_id = parseInt(msg.seq_id, 10);
    if (msg.since_seq !== undefined) msg.since_seq = parseInt(msg.since_seq, 10);
    if (msg.ts !== undefined) msg.ts = parseFloat(msg.ts);

    frames.push(msg);
    offset = bodyEnd;
  }
  return frames;
}

// -------------------- INGESTING MESSAGES (ZERO DUPLICATES!) --------------------
function handleIncomingFrame(frame) {
  if (!frame || !frame.type) return;
  if (frame.seq_id && frame.seq_id > state.lastSeqId) {
    state.lastSeqId = frame.seq_id;
  }
  if (frame.type === "CHAT") {
    ingestMessage(frame);
  } else if (frame.type === "DELETE") {
    applyDelete(frame);
  }
}

function ingestMessage(msg) {
  if (!msg || !msg.client_msg_id) return;
  if (msg.seq_id && msg.seq_id > state.lastSeqId) {
    state.lastSeqId = msg.seq_id;
  }
  if (state.seenClientMsgIds.has(msg.client_msg_id)) {
    return; // Deduplicated!
  }
  state.seenClientMsgIds.add(msg.client_msg_id);

  // If this message came from a brand-new user or group, refresh the sidebar list
  if (msg.chat_type === "group") {
    if (!state.groups.some((g) => g.name === msg.recipient)) {
      refreshUsersAndGroups();
    }
  } else {
    const peer = msg.sender === state.username ? msg.recipient : msg.sender;
    if (peer !== state.username && !state.users.includes(peer)) {
      refreshUsersAndGroups();
    }
  }

  const key = getChatKeyForMessage(msg);
  if (!state.messagesByChat[key]) state.messagesByChat[key] = [];
  const list = state.messagesByChat[key];
  list.push(msg);
  list.sort((a, b) => (a.seq_id || 0) - (b.seq_id || 0));

  const activeKey = state.activeChat
    ? `${state.activeChat.type}:${state.activeChat.id}`
    : null;

  if (activeKey === key) {
    renderActiveMessages();
  } else {
    state.unreadByChat[key] = (state.unreadByChat[key] || 0) + 1;
    renderSidebar();
  }
}

function applyDelete(ev) {
  const targetId = ev.client_msg_id;
  if (!targetId) return;
  const key = getChatKeyForMessage(ev);
  const list = state.messagesByChat[key];
  if (!list) return;
  const idx = list.findIndex((m) => m.client_msg_id === targetId);
  if (idx !== -1) {
    list.splice(idx, 1);
    const activeKey = state.activeChat
      ? `${state.activeChat.type}:${state.activeChat.id}`
      : null;
    if (activeKey === key) {
      renderActiveMessages();
    }
  }
}

// -------------------- RENDERING UI --------------------
function renderSidebar() {
  usersList.innerHTML = "";
  for (const u of state.users) {
    if (u === state.username) continue;
    const key = `direct:${u}`;
    const li = document.createElement("li");
    li.className = "chat-item";
    if (
      state.activeChat &&
      state.activeChat.type === "direct" &&
      state.activeChat.id === u
    ) {
      li.classList.add("active");
    }
    const nameSpan = document.createElement("span");
    nameSpan.textContent = u;
    li.appendChild(nameSpan);

    const unread = state.unreadByChat[key] || 0;
    if (unread > 0) {
      const pill = document.createElement("span");
      pill.className = "unread-pill";
      pill.textContent = String(unread);
      li.appendChild(pill);
    }

    li.addEventListener("click", () => selectChat("direct", u, u));
    usersList.appendChild(li);
  }

  groupsList.innerHTML = "";
  for (const g of state.groups) {
    const key = `group:${g.name}`;
    const li = document.createElement("li");
    li.className = "chat-item";
    if (
      state.activeChat &&
      state.activeChat.type === "group" &&
      state.activeChat.id === g.name
    ) {
      li.classList.add("active");
    }
    const nameSpan = document.createElement("span");
    nameSpan.textContent = `# ${g.name}`;
    li.appendChild(nameSpan);

    const unread = state.unreadByChat[key] || 0;
    if (unread > 0) {
      const pill = document.createElement("span");
      pill.className = "unread-pill";
      pill.textContent = String(unread);
      li.appendChild(pill);
    }

    const memberStr = (g.members || []).join(", ");
    li.addEventListener("click", () =>
      selectChat("group", g.name, `# ${g.name} (${memberStr})`)
    );
    groupsList.appendChild(li);
  }
}

function selectChat(type, id, title) {
  state.activeChat = { type, id, title };
  const key = `${type}:${id}`;
  state.unreadByChat[key] = 0;
  chatHeader.textContent = title;
  messageForm.hidden = false;
  sidebar.classList.remove("open");
  renderSidebar();
  renderActiveMessages();
}

function renderActiveMessages() {
  if (!state.activeChat) return;
  const key = `${state.activeChat.type}:${state.activeChat.id}`;
  messagesBox.innerHTML = "";
  const list = state.messagesByChat[key] || [];
  if (list.length === 0) {
    const empty = document.createElement("div");
    empty.className = "empty-state";
    empty.textContent = "No messages yet. Say hello!";
    messagesBox.appendChild(empty);
  } else {
    for (const m of list) appendMessageBubble(m);
  }
}

function appendMessageBubble(msg) {
  const empty = messagesBox.querySelector(".empty-state");
  if (empty) empty.remove();

  const bubble = document.createElement("div");
  bubble.className = `msg-bubble ${msg.sender === state.username ? "mine" : ""}`;

  const meta = document.createElement("div");
  meta.className = "msg-meta";
  const ts = msg.ts
    ? new Date(msg.ts * 1000).toLocaleTimeString([], {
        hour: "2-digit",
        minute: "2-digit",
        second: "2-digit",
      })
    : "";
  meta.textContent = `${msg.sender} • ${ts}`;

  const bodyDiv = document.createElement("div");
  bodyDiv.className = "msg-body";
  // textContent guarantees exact special characters (\n, \t, quotes, Arabic, |, \)
  bodyDiv.textContent = msg.body;

  bubble.appendChild(meta);
  bubble.appendChild(bodyDiv);
  messagesBox.appendChild(bubble);
  messagesBox.scrollTop = messagesBox.scrollHeight;
}

// -------------------- TRANSPORT CONTROLLER (PROTOCOL A & B) --------------------
function stopTransports() {
  if (state.wsReconnectTimer) {
    clearTimeout(state.wsReconnectTimer);
    state.wsReconnectTimer = null;
  }
  if (state.wsWatchdogTimer) {
    clearInterval(state.wsWatchdogTimer);
    state.wsWatchdogTimer = null;
  }
  if (state.ws) {
    state.ws.onclose = null;
    state.ws.onerror = null;
    try {
      state.ws.close();
    } catch (_) {}
    state.ws = null;
  }
  state.pollingActive = false;
  if (state.pollTimer) {
    clearTimeout(state.pollTimer);
    state.pollTimer = null;
  }
  if (state.pollAbort) {
    state.pollAbort.abort();
    state.pollAbort = null;
  }
}

function startActiveTransport() {
  stopTransports();
  if (!state.token) return;
  if (state.protocol === "WS-JSON") {
    connectWebSocket();
  } else {
    startHttpPoll();
  }
}

// Protocol A: WebSocket + JSON
function connectWebSocket() {
  if (!state.token || state.protocol !== "WS-JSON") return;
  const wsProto = location.protocol === "https:" ? "wss" : "ws";
  const url = `${wsProto}://${location.host}/ws?token=${encodeURIComponent(
    state.token
  )}&since=${state.lastSeqId}`;
  const ws = new WebSocket(url);
  state.ws = ws;
  state.wsLastActivity = Date.now();

  ws.onopen = () => {
    state.wsLastActivity = Date.now();
    setStatus(true, "Connected (WS-JSON)");
    if (state.wsWatchdogTimer) clearInterval(state.wsWatchdogTimer);
    state.wsWatchdogTimer = setInterval(() => {
      if (state.ws !== ws) return;
      if (ws.readyState === WebSocket.OPEN && Date.now() - state.wsLastActivity > 7000) {
        // Server pings every 2s; >7s silence means the network dropped (e.g., airplane mode)
        setStatus(false, "Reconnecting...");
        try {
          ws.close();
        } catch (_) {}
      }
    }, 2000);
  };

  ws.onmessage = (evt) => {
    state.wsLastActivity = Date.now();
    try {
      const data = JSON.parse(evt.data);
      if (data.type === "PING") {
        ws.send(JSON.stringify({ type: "PONG", ts: data.ts ?? Date.now() / 1000 }));
      } else if (data.type === "CHAT" || data.type === "DELETE") {
        handleIncomingFrame(data);
      } else if (data.type === "ACK") {
        if (data.seq_id && data.seq_id > state.lastSeqId) {
          state.lastSeqId = data.seq_id;
        }
      }
    } catch (_) {}
  };

  ws.onclose = () => {
    if (state.wsWatchdogTimer) {
      clearInterval(state.wsWatchdogTimer);
      state.wsWatchdogTimer = null;
    }
    setStatus(false, "Reconnecting...");
    if (state.token && state.protocol === "WS-JSON") {
      state.wsReconnectTimer = setTimeout(connectWebSocket, 1000);
    }
  };

  ws.onerror = () => {
    try {
      ws.close();
    } catch (_) {}
  };
}

function handleSessionExpired() {
  if (!state.token) return;
  if (state.rosterTimer) {
    clearInterval(state.rosterTimer);
    state.rosterTimer = null;
  }
  stopTransports();
  state.token = null;
  state.username = null;
  chatScreen.hidden = true;
  authScreen.hidden = false;
  passwordInput.value = "";
  authError.textContent = "Session expired (database reset). Please log in again.";
  authError.hidden = false;
}

// Protocol B: Custom CSEN/1.0 over HTTP POST /csen
async function syncOnceHttp() {
  if (!state.token || state.protocol !== "HTTP-CUSTOM") return;
  const syncBytes = encodeCsenFrame({
    type: "SYNC",
    user: state.username,
    since_seq: state.lastSeqId,
  });
  state.pollAbort = new AbortController();
  const resp = await fetch("/csen", {
    method: "POST",
    headers: authHeaders({ "Content-Type": "application/octet-stream" }),
    body: syncBytes,
    signal: state.pollAbort.signal,
  });
  if (resp.status === 401) {
    handleSessionExpired();
    return;
  }
  if (!resp.ok) throw new Error(`Poll failed: ${resp.status}`);
  setStatus(true, "Connected (CSEN/1.0)");
  const buf = await resp.arrayBuffer();
  const frames = decodeCsenFrames(buf);
  for (const f of frames) handleIncomingFrame(f);
}

async function startHttpPoll() {
  state.pollingActive = true;
  while (state.pollingActive && state.token && state.protocol === "HTTP-CUSTOM") {
    try {
      await syncOnceHttp();
      await new Promise((r) => {
        state.pollTimer = setTimeout(r, 700);
      });
    } catch (_) {
      if (!state.pollingActive) break;
      setStatus(false, "Reconnecting...");
      await new Promise((r) => {
        state.pollTimer = setTimeout(r, 1200);
      });
    }
  }
}

// Refresh users & groups list from server
async function refreshUsersAndGroups() {
  if (!state.token) return;
  try {
    const [uResp, gResp] = await Promise.all([
      fetch("/users", { headers: authHeaders() }),
      fetch("/groups", { headers: authHeaders() }),
    ]);
    if (uResp.status === 401 || gResp.status === 401) {
      handleSessionExpired();
      return;
    }
    if (uResp.ok) {
      state.users = await uResp.json();
    }
    if (gResp.ok) {
      state.groups = await gResp.json();
    }
    renderSidebar();
  } catch (_) {}
}

// Instant reconnect trigger when phone turns off airplane mode or returns to foreground
window.addEventListener("online", () => {
  if (state.token) {
    refreshUsersAndGroups();
    startActiveTransport();
  }
});

document.addEventListener("visibilitychange", () => {
  if (document.visibilityState === "visible" && state.token) {
    refreshUsersAndGroups();
    if (
      state.protocol === "WS-JSON" &&
      (!state.ws || state.ws.readyState !== WebSocket.OPEN)
    ) {
      startActiveTransport();
    }
  }
});

// -------------------- SENDING MESSAGES --------------------
async function sendChatMessage(bodyText) {
  if (!state.activeChat || !bodyText.trim()) return;
  const clientMsgId = makeMsgId();
  const frame = {
    type: "CHAT",
    client_msg_id: clientMsgId,
    sender: state.username,
    recipient: state.activeChat.id,
    chat_type: state.activeChat.type,
    body: bodyText,
  };

  if (state.protocol === "WS-JSON") {
    if (!state.ws || state.ws.readyState !== WebSocket.OPEN) {
      alert("You are currently offline. Please wait for reconnection.");
      return;
    }
    state.ws.send(JSON.stringify(frame));
  } else {
    try {
      const frameBytes = encodeCsenFrame(frame);
      const resp = await fetch("/csen", {
        method: "POST",
        headers: authHeaders({ "Content-Type": "application/octet-stream" }),
        body: frameBytes,
      });
      if (!resp.ok) {
        alert("Send failed — check your connection.");
        return;
      }
      // Pull our own saved message immediately so it renders with server seq_id & ts
      await syncOnceHttp();
    } catch (_) {
      alert("Send failed — check your connection.");
    }
  }
}

// -------------------- EVENT LISTENERS --------------------
tabLogin.addEventListener("click", () => {
  state.authMode = "login";
  tabLogin.classList.add("active");
  tabRegister.classList.remove("active");
  authSubmitBtn.textContent = "Log In";
  authError.hidden = true;
});

tabRegister.addEventListener("click", () => {
  state.authMode = "register";
  tabRegister.classList.add("active");
  tabLogin.classList.remove("active");
  authSubmitBtn.textContent = "Create Account";
  authError.hidden = true;
});

authForm.addEventListener("submit", async (e) => {
  e.preventDefault();
  authError.hidden = true;
  const endpoint = state.authMode === "register" ? "/register" : "/login";
  try {
    const resp = await fetch(endpoint, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        username: usernameInput.value.trim(),
        password: passwordInput.value,
      }),
    });
    const data = await resp.json();
    if (!resp.ok || !data.token) {
      authError.textContent = data.detail || data.error || "Authentication failed.";
      authError.hidden = false;
      return;
    }

    state.username = data.username;
    state.token = data.token;
    state.users = [];
    state.groups = [];
    state.messagesByChat = {};
    state.unreadByChat = {};
    state.seenClientMsgIds = new Set();
    state.lastSeqId = 0;
    state.activeChat = null;

    meLabel.textContent = state.username;
    authScreen.hidden = true;
    chatScreen.hidden = false;
    chatHeader.textContent = "Select a user or group to start chatting";
    messagesBox.innerHTML =
      '<div class="empty-state">Choose a conversation from the left menu.</div>';
    messageForm.hidden = true;

    await refreshUsersAndGroups();
    startActiveTransport();

    if (state.rosterTimer) clearInterval(state.rosterTimer);
    state.rosterTimer = setInterval(refreshUsersAndGroups, 5000);
  } catch (_) {
    authError.textContent = "Could not reach the server.";
    authError.hidden = false;
  }
});

protocolSelect.addEventListener("change", () => {
  const prev = state.protocol;
  state.protocol = protocolSelect.value;
  if (prev === "HTTP-CUSTOM" && state.token) {
    fetch("/csen/disconnect", {
      method: "POST",
      headers: authHeaders(),
    }).catch(() => {});
  }
  startActiveTransport();
});

logoutBtn.addEventListener("click", () => {
  if (state.protocol === "HTTP-CUSTOM" && state.token) {
    fetch("/csen/disconnect", {
      method: "POST",
      headers: authHeaders(),
    }).catch(() => {});
  }
  if (state.rosterTimer) {
    clearInterval(state.rosterTimer);
    state.rosterTimer = null;
  }
  stopTransports();
  state.token = null;
  state.username = null;
  chatScreen.hidden = true;
  authScreen.hidden = false;
  passwordInput.value = "";
});

toggleSidebarBtn.addEventListener("click", () => {
  sidebar.classList.toggle("open");
});

refreshUsersBtn.addEventListener("click", refreshUsersAndGroups);

messageForm.addEventListener("submit", async (e) => {
  e.preventDefault();
  const text = messageInput.value;
  if (!text.trim()) return;
  messageInput.value = "";
  await sendChatMessage(text);
});

messageInput.addEventListener("keydown", (e) => {
  if (e.key === "Enter" && !e.shiftKey) {
    e.preventDefault();
    messageForm.requestSubmit();
  }
});

// Group Modal
openGroupModalBtn.addEventListener("click", async () => {
  await refreshUsersAndGroups();
  groupMembersCheckboxes.innerHTML = "";
  groupError.hidden = true;
  for (const u of state.users) {
    if (u === state.username) continue;
    const lbl = document.createElement("label");
    const cb = document.createElement("input");
    cb.type = "checkbox";
    cb.value = u;
    lbl.appendChild(cb);
    lbl.appendChild(document.createTextNode(u));
    groupMembersCheckboxes.appendChild(lbl);
  }
  groupModal.hidden = false;
});

cancelGroupBtn.addEventListener("click", () => {
  groupModal.hidden = true;
});

groupForm.addEventListener("submit", async (e) => {
  e.preventDefault();
  groupError.hidden = true;
  const selected = Array.from(
    groupMembersCheckboxes.querySelectorAll("input:checked")
  ).map((el) => el.value);

  try {
    const resp = await fetch("/groups", {
      method: "POST",
      headers: authHeaders({ "Content-Type": "application/json" }),
      body: JSON.stringify({
        name: groupNameInput.value.trim(),
        members: selected,
      }),
    });
    const data = await resp.json();
    if (!resp.ok || !data.ok) {
      groupError.textContent = data.detail || data.error || "Could not create group.";
      groupError.hidden = false;
      return;
    }
    groupNameInput.value = "";
    groupModal.hidden = true;
    await refreshUsersAndGroups();
  } catch (_) {
    groupError.textContent = "Server error.";
    groupError.hidden = false;
  }
});
