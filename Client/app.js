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
    return `group:${msg.recipient}`;
  }
  const peer = msg.sender === state.username ? msg.recipient : msg.sender;
  return `direct:${peer}`;
}

function setStatus(online, label) {
  statusBadge.textContent = label || (online ? "Connected" : "Reconnecting...");
  statusBadge.className = `status-badge ${online ? "online" : "offline"}`;
}
// ---------- HTTP helper ----------
async function api(path, method = "GET", body) {
  const r = await fetch(path, {
    method,
    headers: { "Content-Type": "application/json", Authorization: "Bearer " + state.token },
    body: body ? JSON.stringify(body) : undefined,
  });
  const d = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(d.detail || r.status);
  return d;
}

// ---------- Protocol B: CSEN/1.0 ----------
const utf8Encoder = new TextEncoder();
const utf8Decoder = new TextDecoder("utf-8");

function encodeFrame(msg) {
  const body = utf8Encoder.encode(msg.body ?? "");
  let head = "CSEN/1.0\n";
  for (const [k, v] of Object.entries(msg)) {
    if (k !== "body") head += `${k.toUpperCase().replace(/_/g, "-")}:${v}\n`;
  }
  const h = utf8Encoder.encode(head + `BODY-LEN:${body.length}\n\n`);
  const out = new Uint8Array(h.length + body.length);
  out.set(h); out.set(body, h.length);
  return out;
}

function decodeFrames(buf) {
  const frames = [];
  let pos = 0;
  while (pos < buf.length) {
    let end = pos;
    while (end < buf.length - 1 && !(buf[end] === 10 && buf[end + 1] === 10)) end++;
    if (end >= buf.length - 1) break;
    const lines = utf8Decoder.decode(buf.subarray(pos, end)).split("\n");
    if (lines[0] !== "CSEN/1.0") break;
    const m = {};
    for (const line of lines.slice(1)) {
      const c = line.indexOf(":");
      m[line.slice(0, c).toLowerCase().replace(/-/g, "_")] = line.slice(c + 1);
    }
    const start = end + 2, n = Number(m.body_len);
    if (m.type === "CHAT") m.body = utf8Decoder.decode(buf.subarray(start, start + n));
    if (m.seq_id !== undefined) m.seq_id = Number(m.seq_id);
    if (m.ts !== undefined) m.ts = Number(m.ts);
    frames.push(m);
    pos = start + n;
  }
  return frames;
}

async function csen(frame) {
  const res = await fetch("/csen", {
    method: "POST",
    headers: { Authorization: "Bearer " + state.token },
    body: encodeFrame(frame),
    signal: AbortSignal.timeout(5000),
  });
  return decodeFrames(new Uint8Array(await res.arrayBuffer()));
}

// ---------- incoming frames (both protocols) ----------
function activeKey() {
  return state.activeChat ? `${state.activeChat.type}:${state.activeChat.id}` : null;
}

function renderMessages() {
  if (!state.activeChat) return;
  messagesBox.innerHTML = "";
  for (const m of state.messagesByChat[activeKey()] || []) appendMessageBubble(m);
}

function ingestMessage(msg) {
  if (msg.seq_id > state.lastSeqId) state.lastSeqId = msg.seq_id;
  const key = getChatKeyForMessage(msg);
  const list = state.messagesByChat[key] || (state.messagesByChat[key] = []);
  const old = list.find((m) => m.client_msg_id === msg.client_msg_id);
  if (old) Object.assign(old, msg, { pending: false });      // no duplicates
  else {
    list.push(msg);
    if (key !== activeKey() && msg.sender !== state.username) {
      state.unreadByChat[key] = (state.unreadByChat[key] || 0) + 1;
      renderSidebar();
    }
  }
  list.sort((a, b) => a.ts - b.ts);
  if (key === activeKey()) renderMessages();
}

function settle(id, error) {                 // the server answered one of our messages
  state.outbox = state.outbox.filter((f) => f.client_msg_id !== id);
  for (const list of Object.values(state.messagesByChat)) {
    const m = list.find((x) => x.client_msg_id === id);
    if (m) { m.pending = false; m.failed = error; }
  }
  renderMessages();
}

function handle(f) {
  if (f.type === "CHAT") ingestMessage(f);
  else if (f.type === "DELETE") removeMessage(f);
  else if (f.type === "ACK") settle(f.client_msg_id);
  else if (f.type === "ERROR" && f.client_msg_id) settle(f.client_msg_id, f.code);
  else if (f.type === "PING" && state.ws?.readyState === WebSocket.OPEN)
    state.ws.send(JSON.stringify({ type: "PONG", ts: f.ts }));
}
function removeMessage(ev) {               // someone deleted a message for everyone
  if (Number(ev.seq_id) > state.lastSeqId) state.lastSeqId = Number(ev.seq_id);
  for (const key in state.messagesByChat)
    state.messagesByChat[key] = state.messagesByChat[key].filter((m) => m.client_msg_id !== ev.client_msg_id);
  renderMessages();
}

function deleteMessage(id) {
  if (!confirm("Delete for everyone?")) return;
  const frame = { type: "DELETE", client_msg_id: id };
  const offline = () => alert("You are offline. Try again when connected.");
  if (state.protocol !== "WS-JSON") csen(frame).catch(offline);
  else if (state.ws?.readyState === WebSocket.OPEN) state.ws.send(JSON.stringify(frame));
  else offline();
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
      selectChat("group", g.group_id, `# ${g.name}`)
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
  const ts = msg.ts
    ? new Date(msg.ts * 1000).toLocaleTimeString([], {
        hour: "2-digit",
        minute: "2-digit",
        second: "2-digit",
      })
    : "";
  meta.textContent = `${msg.sender} • ${ts}` +
    (msg.pending ? " • sending" : "") + (msg.failed ? ` • not sent: ${msg.failed}` : "");

  const bodyDiv = document.createElement("div");
  bodyDiv.className = "msg-body";
  // textContent guarantees exact special characters (\n, \t, quotes, Arabic, |, \)
  bodyDiv.textContent = msg.body;

  if (msg.sender === state.username && !msg.pending && !msg.failed)
    bubble.onclick = () => deleteMessage(msg.client_msg_id);
  bubble.appendChild(meta);
  bubble.appendChild(bodyDiv);
  messagesBox.appendChild(bubble);
  messagesBox.scrollTop = messagesBox.scrollHeight;
}

// ---------- transports ----------
let pollRun = 0, lastRx = 0, flushing = false;
const sentOnSocket = new Set();
state.outbox = [];

function stopTransports() {
  pollRun++;                                  // ends any old polling loop
  clearTimeout(state.wsReconnectTimer);
  if (state.ws) {
    state.ws.onopen = state.ws.onmessage = state.ws.onclose = null;
    state.ws.close();
    state.ws = null;
  }
}

function startActiveTransport() {
  stopTransports();
  if (!state.token) return;
  if (state.protocol === "WS-JSON") connectWebSocket();
  else pollLoop(pollRun);
}

function connectWebSocket() {                 // Protocol A
  const scheme = location.protocol === "https:" ? "wss" : "ws";
  const ws = new WebSocket(`${scheme}://${location.host}/ws?token=${state.token}&since=${state.lastSeqId}`);
  state.ws = ws;
  lastRx = Date.now();
  sentOnSocket.clear();
  ws.onopen = () => { lastRx = Date.now(); setStatus(true, "Connected (A)"); flush(); };
  ws.onmessage = (e) => { lastRx = Date.now(); handle(JSON.parse(e.data)); };
  ws.onclose = () => {
    setStatus(false);
    state.wsReconnectTimer = setTimeout(connectWebSocket, 1500);
  };
}

async function pollLoop(run) {                // Protocol B
  while (run === pollRun && state.token) {
    try {
      const frames = await csen({ type: "SYNC", user: state.username, since_seq: state.lastSeqId });
      setStatus(true, "Connected (B)");
      frames.forEach(handle);
      await flush();
    } catch (e) { setStatus(false); }
    await new Promise((r) => setTimeout(r, 700));
  }
}

async function flush() {                      // send everything still waiting
  if (state.protocol === "WS-JSON") {
    if (state.ws?.readyState !== WebSocket.OPEN) return;
    for (const f of state.outbox)
      if (!sentOnSocket.has(f.client_msg_id)) {
        sentOnSocket.add(f.client_msg_id);
        state.ws.send(JSON.stringify(f));
      }
    return;
  }
  if (flushing) return;
  flushing = true;
  try {
    while (state.outbox.length) handle((await csen(state.outbox[0]))[0]);
  } catch (e) { /* offline: retry on the next poll */ }
  flushing = false;
}

async function refreshUsersAndGroups() {
  if (!state.token) return;
  try {
    state.users = await api("/users");
    state.groups = (await api("/groups")).map((name) => ({ group_id: name, name, members: [] }));
    renderSidebar();
  } catch (e) {}
}

setInterval(refreshUsersAndGroups, 5000);
setInterval(() => {                           // reconnect a silent WebSocket
  if (state.token && state.protocol === "WS-JSON" && Date.now() - lastRx > 8000) startActiveTransport();
}, 1000);
window.addEventListener("online", () => state.token && startActiveTransport());

// ---------- sending ----------
function sendChatMessage(body) {
  if (!state.activeChat || !body.trim()) return;
  const frame = {
    type: "CHAT", client_msg_id: makeMsgId(), sender: state.username,
    recipient: state.activeChat.id, chat_type: state.activeChat.type, body,
  };
  state.outbox.push(frame);
  ingestMessage({ ...frame, ts: Date.now() / 1000, pending: true });
  flush();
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
  const creds = { username: usernameInput.value.trim(), password: passwordInput.value };
  try {
    if (state.authMode === "register") await api("/register", "POST", creds);
    const d = await api("/login", "POST", creds);
    state.username = d.username;
    state.token = d.token;
    meLabel.textContent = d.username;
    authScreen.hidden = true;
    chatScreen.hidden = false;
    await refreshUsersAndGroups();
    startActiveTransport();
  } catch (e) {
    authError.textContent = e.message;
    authError.hidden = false;
  }
});

protocolSelect.addEventListener("change", () => {
  state.protocol = protocolSelect.value;
  startActiveTransport();
});

logoutBtn.addEventListener("click", () => location.reload());   // clears the old user's chats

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
  if (e.key === "Enter" && !e.shiftKey && matchMedia("(pointer:fine)").matches) {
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
    const name = groupNameInput.value.trim();
    await api("/groups", "POST", { name });
    for (const username of selected)
      await api(`/groups/${encodeURIComponent(name)}/members`, "POST", { username });
    groupNameInput.value = "";
    groupModal.hidden = true;
    await refreshUsersAndGroups();
  } catch (e) {
    groupError.textContent = e.message;
    groupError.hidden = false;
  }
});