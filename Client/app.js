const state = {
  authMode: "login", // 'login' or 'register'
  username: null,
  token: null,
  protocol: "WS-JSON", // 'WS-JSON' or 'HTTP-CUSTOM'
  sessionId: crypto.randomUUID ? crypto.randomUUID() : String(Date.now()),
  users: [],
  groups: [],
  activeChat: null, // { type: 'direct', id: 'bob' } or { type: 'group', id: 1, name: '...' }
  messagesByChat: {}, // key -> array of message objects
  unreadByChat: {},   // key -> count
  seenClientMsgIds: new Set(),
  lastSeqId: 0,
  ws: null,
  wsReconnectTimer: null,
  pollAbort: null,
  pollingActive: false,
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

// -------------------- HELPER: UNIQUE IDs & CHAT KEYS --------------------
function makeMsgId() {
  if (window.crypto && crypto.randomUUID) return crypto.randomUUID();
  return `${Date.now()}-${Math.random().toString(16).slice(2)}`;
}

function getChatKeyForMessage(msg) {
  if (msg.chat_type === "group") {
    return `group:${msg.group_id}`;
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

function encodeCsenFrame(fields, bodyStr) {
  const bodyBytes = utf8Encoder.encode(bodyStr);
  const lines = ["CSEN/1.0"];
  for (const [k, v] of Object.entries(fields)) {
    const clean = v === null || v === undefined ? "" : String(v).replace(/[\r\n]/g, "");
    lines.push(`${k}: ${clean}`);
  }
  lines.push(`BODY-LEN: ${bodyBytes.length}`);
  const headerBytes = utf8Encoder.encode(lines.join("\n") + "\n\n");
  const combined = new Uint8Array(headerBytes.length + bodyBytes.length);
  combined.set(headerBytes, 0);
  combined.set(bodyBytes, headerBytes.length);
  return combined;
}

function findDoubleNewline(bytes, start) {
  for (let i = start; i < bytes.length - 1; i++) {
    if (bytes[i] === 10 && bytes[i + 1] === 10) return i;
  }
  return -1;
}

function decodeCsenBatch(arrayBuffer) {
  const raw = new Uint8Array(arrayBuffer);
  const sep = findDoubleNewline(raw, 0);
  if (sep === -1) return [];
  const topLines = utf8Decoder.decode(raw.slice(0, sep)).split("\n");
  let count = 0;
  for (const line of topLines.slice(1)) {
    if (line.toUpperCase().startsWith("COUNT:")) {
      count = parseInt(line.split(":")[1].trim(), 10) || 0;
    }
  }

  let offset = sep + 2;
  const messages = [];
  for (let i = 0; i < count; i++) {
    while (offset < raw.length && raw[offset] === 10) offset++;
    const fSep = findDoubleNewline(raw, offset);
    if (fSep === -1) break;
    const hLines = utf8Decoder.decode(raw.slice(offset, fSep)).split("\n");
    const headers = {};
    for (const line of hLines.slice(1)) {
      const idx = line.indexOf(":");
      if (idx !== -1) {
        headers[line.slice(0, idx).trim().toUpperCase()] = line.slice(idx + 1).trim();
      }
    }
    const bodyLen = parseInt(headers["BODY-LEN"] || "0", 10);
    const bodyStart = fSep + 2;
    const bodyEnd = bodyStart + bodyLen;
    const body = utf8Decoder.decode(raw.slice(bodyStart, bodyEnd));
    offset = bodyEnd;

    messages.push({
      seq_id: parseInt(headers["SEQ-ID"], 10),
      client_msg_id: headers["CLIENT-MSG-ID"],
      sender: headers["SENDER"],
      recipient: headers["RECIPIENT"] || null,
      group_id: headers["GROUP-ID"] ? parseInt(headers["GROUP-ID"], 10) : null,
      chat_type: headers["CHAT-TYPE"] || "direct",
      protocol: headers["PROTOCOL"] || "HTTP-CUSTOM",
      created_at: parseFloat(headers["CREATED-AT"] || "0"),
      body,
    });
  }
  return messages;
}

// -------------------- INGESTING MESSAGES (ZERO DUPLICATES!) --------------------
function ingestMessage(msg) {
  if (!msg || !msg.client_msg_id) return;
  if (msg.seq_id && msg.seq_id > state.lastSeqId) {
    state.lastSeqId = msg.seq_id;
  }
  if (state.seenClientMsgIds.has(msg.client_msg_id)) {
    return; // Deduplicated!
  }
  state.seenClientMsgIds.add(msg.client_msg_id);

  const key = getChatKeyForMessage(msg);
  if (!state.messagesByChat[key]) state.messagesByChat[key] = [];
  state.messagesByChat[key].push(msg);

  const activeKey = state.activeChat
    ? `${state.activeChat.type}:${state.activeChat.id}`
    : null;

  if (activeKey === key) {
    appendMessageBubble(msg);
  } else {
    state.unreadByChat[key] = (state.unreadByChat[key] || 0) + 1;
    renderSidebar();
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
    if (state.activeChat && state.activeChat.type === "direct" && state.activeChat.id === u) {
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
    const key = `group:${g.group_id}`;
    const li = document.createElement("li");
    li.className = "chat-item";
    if (
      state.activeChat &&
      state.activeChat.type === "group" &&
      state.activeChat.id === g.group_id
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

    li.addEventListener("click", () =>
      selectChat("group", g.group_id, `# ${g.name} (${g.members.join(", ")})`)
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
  const ts = msg.created_at
    ? new Date(msg.created_at * 1000).toLocaleTimeString([], {
        hour: "2-digit",
        minute: "2-digit",
        second: "2-digit",
      })
    : "";
  meta.textContent = `${msg.sender} • ${ts} • ${msg.protocol}`;

  const bodyDiv = document.createElement("div");
  bodyDiv.className = "msg-body";
  // textContent guarantees exact special characters (\n, \t, quotes, Arabic, |, \)
  bodyDiv.textContent = msg.body;

  bubble.appendChild(meta);
  bubble.appendChild(bodyDiv);
  messagesBox.appendChild(bubble);
  messagesBox.scrollTop = messagesBox.scrollHeight;
}

// -------------------- TRANSPORT CONTROLLER (SWITCH BETWEEN PROTOCOL A & B) --------------------
function stopTransports() {
  if (state.wsReconnectTimer) {
    clearTimeout(state.wsReconnectTimer);
    state.wsReconnectTimer = null;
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
    startHttpLongPoll();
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

  ws.onopen = () => {
    setStatus(true, "Connected (WS-JSON)");
  };

  ws.onmessage = (evt) => {
    try {
      const data = JSON.parse(evt.data);
      if (data.type === "PING") {
        ws.send(JSON.stringify({ type: "PONG" }));
      } else if (data.type === "SYNC") {
        if (data.users) state.users = data.users;
        if (data.groups) state.groups = data.groups;
        renderSidebar();
        for (const m of data.messages || []) ingestMessage(m);
      } else if (data.type === "CHAT") {
        ingestMessage(data.message);
      } else if (data.type === "USERS") {
        state.users = data.users || [];
        renderSidebar();
      } else if (data.type === "GROUP_NEW" && data.group) {
        if (!state.groups.some((g) => g.group_id === data.group.group_id)) {
          state.groups.push(data.group);
          renderSidebar();
        }
      }
    } catch (_) {}
  };

  ws.onclose = () => {
    setStatus(false, "Reconnecting...");
    if (state.token && state.protocol === "WS-JSON") {
      state.wsReconnectTimer = setTimeout(connectWebSocket, 1500);
    }
  };

  ws.onerror = () => {
    try {
      ws.close();
    } catch (_) {}
  };
}

// Protocol B: Custom CSEN/1.0 over HTTP Long-Polling
async function startHttpLongPoll() {
  state.pollingActive = true;
  while (state.pollingActive && state.token && state.protocol === "HTTP-CUSTOM") {
    try {
      state.pollAbort = new AbortController();
      const url = `/api/custom/poll?token=${encodeURIComponent(
        state.token
      )}&session_id=${encodeURIComponent(state.sessionId)}&since=${state.lastSeqId}`;
      const resp = await fetch(url, { signal: state.pollAbort.signal });
      if (!resp.ok) throw new Error("Poll failed");
      setStatus(true, "Connected (HTTP-CUSTOM)");
      const buf = await resp.arrayBuffer();
      const msgs = decodeCsenBatch(buf);
      for (const m of msgs) ingestMessage(m);
    } catch (err) {
      if (!state.pollingActive) break;
      setStatus(false, "Reconnecting...");
      await new Promise((r) => setTimeout(r, 1500));
    }
  }
}

// Refresh users & groups list
async function refreshUsersAndGroups() {
  if (!state.token) return;
  try {
    const resp = await fetch(`/api/state?token=${encodeURIComponent(state.token)}`);
    if (!resp.ok) return;
    const data = await resp.json();
    state.users = data.users || [];
    state.groups = data.groups || [];
    renderSidebar();
  } catch (_) {}
}

// Instant reconnect trigger when phone turns off airplane mode!
window.addEventListener("online", () => {
  if (state.token) {
    refreshUsersAndGroups();
    startActiveTransport();
  }
});

// -------------------- SENDING MESSAGES --------------------
async function sendChatMessage(bodyText) {
  if (!state.activeChat || !bodyText.length) return;
  const clientMsgId = makeMsgId();
  const isGroup = state.activeChat.type === "group";

  if (state.protocol === "WS-JSON") {
    if (!state.ws || state.ws.readyState !== WebSocket.OPEN) {
      alert("You are currently offline. Please wait for reconnection.");
      return;
    }
    state.ws.send(
      JSON.stringify({
        type: "CHAT",
        client_msg_id: clientMsgId,
        recipient: isGroup ? null : state.activeChat.id,
        group_id: isGroup ? state.activeChat.id : null,
        body: bodyText,
      })
    );
  } else {
    const frameBytes = encodeCsenFrame(
      {
        TYPE: "CHAT",
        TOKEN: state.token,
        "SESSION-ID": state.sessionId,
        "CLIENT-MSG-ID": clientMsgId,
        RECIPIENT: isGroup ? "" : state.activeChat.id,
        "GROUP-ID": isGroup ? state.activeChat.id : "",
      },
      bodyText
    );
    const resp = await fetch("/api/custom/send", {
      method: "POST",
      headers: { "Content-Type": "text/plain; charset=utf-8" },
      body: frameBytes,
    });
    if (!resp.ok) {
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
  const endpoint = state.authMode === "register" ? "/api/register" : "/api/login";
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
    if (!resp.ok || !data.ok) {
      authError.textContent = data.error || "Authentication failed.";
      authError.hidden = false;
      return;
    }

    state.username = data.username;
    state.token = data.token;
    state.users = data.users || [];
    state.groups = data.groups || [];
    state.messagesByChat = {};
    state.unreadByChat = {};
    state.seenClientMsgIds = new Set();
    state.lastSeqId = 0;
    state.activeChat = null;

    meLabel.textContent = state.username;
    authScreen.hidden = true;
    chatScreen.hidden = false;
    renderSidebar();
    startActiveTransport();
  } catch (_) {
    authError.textContent = "Could not reach the server.";
    authError.hidden = false;
  }
});

protocolSelect.addEventListener("change", () => {
  const prev = state.protocol;
  state.protocol = protocolSelect.value;
  if (prev === "HTTP-CUSTOM") {
    fetch(`/api/custom/disconnect?session_id=${encodeURIComponent(state.sessionId)}`, {
      method: "POST",
    }).catch(() => {});
  }
  startActiveTransport();
});

logoutBtn.addEventListener("click", () => {
  if (state.protocol === "HTTP-CUSTOM") {
    fetch(`/api/custom/disconnect?session_id=${encodeURIComponent(state.sessionId)}`, {
      method: "POST",
    }).catch(() => {});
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
  if (!text) return;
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
    const resp = await fetch("/api/groups", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        token: state.token,
        name: groupNameInput.value.trim(),
        members: selected,
      }),
    });
    const data = await resp.json();
    if (!resp.ok || !data.ok) {
      groupError.textContent = data.error || "Could not create group.";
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
