let conversationId = null;
let eventSource = null;
let pendingTrace = [];

const chat = document.getElementById("chat");
const trace = document.getElementById("trace");
const composer = document.getElementById("composer");
const input = document.getElementById("message");
const sendBtn = document.getElementById("send-btn");
const hint = document.getElementById("session-hint");
const statusStrip = document.getElementById("status-strip");

function bubble(text, role) {
  const node = document.createElement("div");
  node.className = `bubble ${role}`;
  node.textContent = text;
  chat.appendChild(node);
  chat.scrollTop = chat.scrollHeight;
  return node;
}

function traceItem(event) {
  const details = document.createElement("details");
  details.className = "trace-item";
  const summary = document.createElement("summary");
  const name = document.createElement("span");
  name.className = "tool-name";
  name.textContent = event.name;
  summary.append(name, document.createTextNode(`(${Object.keys(event.args || {}).length} args)`));
  const pre = document.createElement("pre");
  pre.textContent = JSON.stringify({ args: event.args, result: event.result }, null, 2);
  details.append(summary, pre);
  trace.prepend(details);
}

function updateStatus(event) {
  statusStrip.hidden = false;
  statusStrip.textContent = `Order ${event.order_id}: ${event.status.replaceAll("_", " ")}`;
}

function setBusy(busy) {
  sendBtn.disabled = busy || !conversationId;
  input.disabled = busy || !conversationId;
}

function openPushStream() {
  if (eventSource) eventSource.close();
  eventSource = new EventSource(`/api/genie/${conversationId}/stream`);
  eventSource.onmessage = (message) => {
    const event = JSON.parse(message.data);
    if (event.type === "order_status") updateStatus(event);
    if (event.type === "message" && !pendingTrace.length) bubble(event.text, "genie");
  };
}

async function send(text) {
  if (!conversationId || !text.trim()) return;
  bubble(text, "user");
  input.value = "";
  setBusy(true);
  pendingTrace = [];
  let replyNode = null;

  const response = await fetch(`/api/genie/${conversationId}/messages`, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({ text }),
  });
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";

  const handle = (raw) => {
    if (!raw.startsWith("data: ")) return;
    const event = JSON.parse(raw.slice(6));
    if (event.type === "tool") {
      pendingTrace.push(event);
      traceItem(event);
    } else if (event.type === "reply") {
      if (!replyNode) replyNode = bubble("", "genie");
      replyNode.textContent = replyNode.textContent
        ? `${replyNode.textContent} ${event.text}`
        : event.text;
      chat.scrollTop = chat.scrollHeight;
    } else if (event.type === "order_status") {
      updateStatus(event);
    } else if (event.type === "done") {
      if (!replyNode) bubble(event.reply, "genie");
    }
  };

  while (true) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    const parts = buffer.split("\n\n");
    buffer = parts.pop();
    parts.forEach(handle);
  }
  if (buffer.trim()) handle(buffer.trim());
  pendingTrace = [];
  setBusy(false);
}

document.getElementById("profile-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const allergens = Array.from(document.querySelectorAll("#allergens input:checked"))
    .map((box) => box.value);
  const budgetValue = document.getElementById("budget").value;
  const profile = {
    city: document.getElementById("city").value,
    diet: document.getElementById("diet").value,
    allergens,
    budget: budgetValue ? Number(budgetValue) : null,
  };
  const response = await fetch("/api/genie/conversations", {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify(profile),
  });
  if (!response.ok) {
    bubble("Could not start a session. Check your profile inputs.", "system");
    return;
  }
  const state = await response.json();
  conversationId = state.conversation_id;
  chat.innerHTML = "";
  trace.innerHTML = "";
  statusStrip.hidden = true;
  bubble(
    `Session ready for ${profile.city}, ${profile.diet}` +
    (allergens.length ? `, excluding ${allergens.join(", ")}` : "") +
    (profile.budget ? `, budget ₹${profile.budget}` : "") +
    ". Ask for food to begin.",
    "system"
  );
  hint.textContent = `Token: ${state.profile ? "active" : "missing"} · conversation ${conversationId}`;
  setBusy(false);
  openPushStream();
});

composer.addEventListener("submit", (event) => {
  event.preventDefault();
  send(input.value);
});

document.getElementById("suggestions").addEventListener("click", (event) => {
  const button = event.target.closest("button[data-prompt]");
  if (button && conversationId && !sendBtn.disabled) send(button.dataset.prompt);
});

document.getElementById("clear-trace").addEventListener("click", () => {
  trace.innerHTML = "";
});
