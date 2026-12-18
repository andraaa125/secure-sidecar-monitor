"use strict";

const $ = (id) => document.getElementById(id);
let token = "";
let model = null;
let filter = "all";
let pending = false;
let refreshing = false;
let feedback = "";

function el(tag, className, value) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (value !== undefined) node.textContent = value;
  return node;
}
function badge(value, style = "") {
  return el("span", "tag " + style, value);
}
function formatTime(value) {
  const time = new Date(value);
  return Number.isNaN(time.getTime()) ? "Unknown time" : time.toLocaleString();
}
function human(value) {
  return value.replaceAll("_", " ");
}
function deliveryBadge(channel, status) {
  const labels = {
    DELIVERED: ["accepted", "success"],
    QUEUED: ["queued", "pending"],
    TRANSIENT_FAILURE: ["retry pending", "pending"],
    DISABLED: ["disabled", ""],
    NOT_REQUESTED: ["not requested", ""],
    QUEUE_FULL: ["queue full", "failed"],
    CHANNEL_DISABLED: ["disabled before send", ""],
    STOPPED: ["stopped", "failed"],
    PERMANENT_FAILURE: ["failed", "failed"],
    RETRY_EXHAUSTED: ["retries exhausted", "failed"],
    UNDELIVERED_SHUTDOWN: ["not sent", "failed"],
  };
  const entry = labels[status] || ["unknown", ""];
  return badge(channel + " · " + entry[0], entry[1]);
}
function renderTimeline() {
  const container = $("timeline");
  container.replaceChildren();
  if (!model) return;
  const items = model.timeline.filter(item =>
    filter === "all" ||
    (filter === "alert" && item.kind === "alert") ||
    (filter === "critical" && item.kind === "alert" && item.severity === "CRITICAL")
  );
  if (!items.length) {
    container.append(el("div", "empty", "No activity in this view yet."));
    return;
  }
  for (const item of items) {
    const row = el("article", "entry");
    const isAlert = item.kind === "alert";
    const style = isAlert
      ? (item.severity === "CRITICAL" ? "critical" : "warning")
      : (item.state === "RECOVERED" ? "success" : "");
    row.append(el("div", "entry-dot " + style));
    const content = el("div", "entry-body");
    const heading = el("div", "entry-heading");
    heading.append(
      el("strong", "", isAlert ? human(item.failure_type) : item.label),
      el("time", "", formatTime(item.timestamp))
    );
    content.append(heading);
    const tags = el("div", "entry-tags");
    if (isAlert) {
      content.append(el("div", "entry-detail", human(item.detection_source) + " · " + item.alert_id.slice(0, 8)));
      tags.append(badge(item.severity, style));
      tags.append(deliveryBadge("Email", item.email_status));
      tags.append(deliveryBadge("SMS", item.sms_status));
    } else {
      const cls = item.state === "TEST_ERROR" ? "failed" : item.state === "RECOVERED" ? "success" : "";
      tags.append(badge(human(item.state), cls));
    }
    content.append(tags);
    row.append(content);
    container.append(row);
  }
}
function render() {
  if (!model) return;
  $("health").textContent = human(model.health);
  $("health").className = model.health === "HEALTHY" ? "healthy" : model.health === "UNKNOWN" ? "" : "unhealthy";
  $("monitorStatus").textContent = model.monitor_online ? "Monitor running" : "Monitor unavailable";
  $("total").textContent = model.total;
  $("critical").textContent = model.critical;
  $("emails").textContent = model.email_accepted;
  $("liveTag").textContent = model.monitor_online ? "Live polling" : "Offline";
  $("liveTag").className = "tag " + (model.monitor_online ? "success" : "failed");
  $("banner").textContent = model.monitor_online
    ? "Monitoring active. External notifications follow the channel switches below."
    : "Monitor unavailable. Showing retained local incident history.";
  $("banner").className = "banner" + (model.monitor_online ? "" : " error");
  $("emailDescription").textContent = model.channels.email.configured
    ? "Authenticated Gmail SMTP / TLS" : "SMTP not available";
  $("emailToggle").checked = model.channels.email.enabled;
  $("emailToggle").disabled = pending || !model.channels.email.configured;
  $("actionStatus").textContent = feedback || model.action.message;
  for (const button of document.querySelectorAll("[data-action]")) {
    button.disabled = pending || Boolean(model.action.active) ||
      (!model.monitor_online && button.dataset.action !== "restore") ||
      (button.hasAttribute("data-advanced") && !model.action.advanced);
    if (button.hasAttribute("data-advanced") && !model.action.advanced)
      button.title = "Advanced demo configuration required";
  }
  renderTimeline();
}
async function request(path, options = {}) {
  const res = await fetch(path, {
    ...options,
    headers: {
      "Content-Type": "application/json",
      "X-Dashboard-Token": token,
      ...(options.headers || {})
    },
    cache: "no-store",
  });
  const result = await res.json();
  if (!res.ok) throw new Error(typeof result.detail === "string" ? result.detail : "Request failed");
  return result;
}
async function refresh() {
  if (refreshing) return;
  refreshing = true;
  try {
    model = await request("/api/state");
    render();
  } catch {
    $("banner").textContent = "Dashboard connection unavailable. Retrying…";
    $("banner").className = "banner error";
    $("emailToggle").disabled = true;
    document.querySelectorAll("[data-action]").forEach(b => b.disabled = true);
  } finally { refreshing = false; }
}
async function modify(path, body) {
  if (pending) return;
  pending = true;
  feedback = "";
  render();
  try {
    await request(path, { method: "POST", body: body === undefined ? undefined : JSON.stringify(body) });
    await refresh();
  } catch (error) {
    feedback = error.message;
  } finally {
    pending = false;
    await refresh();
  }
}
document.querySelectorAll("[data-action]").forEach(button => {
  button.disabled = true;
  button.addEventListener("click", () => modify("/api/actions/" + button.dataset.action));
});
$("emailToggle").addEventListener("change", event => {
  const enabled = event.target.checked;
  modify("/api/channels/email", { enabled });
});
document.querySelectorAll("[data-filter]").forEach(button => {
  button.addEventListener("click", () => {
    filter = button.dataset.filter;
    document.querySelectorAll("[data-filter]").forEach(b => b.classList.toggle("active", b === button));
    renderTimeline();
  });
});
async function start() {
  try {
    token = (await request("/api/session")).token;
    await refresh();
  } catch {
    $("banner").textContent = "Unable to initialize dashboard session.";
    $("banner").className = "banner error";
    setTimeout(start, 3000);
    return;
  }
  setInterval(refresh, 2000);
}
start();
