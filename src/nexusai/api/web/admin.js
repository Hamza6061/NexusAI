"use strict";

const $ = id => document.getElementById(id);
const labels = {
    usage_requests_per_day: "Requests per day",
    usage_requests_per_month: "Requests per month",
    usage_research_per_day: "Research per day",
    usage_research_per_month: "Research per month",
    usage_cloud_calls_per_day: "Cloud calls per day",
    usage_cloud_calls_per_month: "Cloud calls per month",
    usage_tokens_per_day: "Tokens per day",
    usage_tokens_per_month: "Tokens per month",
    usage_account_budget_microusd: "Monthly estimated budget (microUSD)"
};
let defaults = {};
let selected = null;
let busy = false;
let auditBefore = null;
const workspace = NexusWorkspace.createClient({onInvalid() {
    selected = null;
    defaults = {};
    $("accounts").replaceChildren();
    $("audit").replaceChildren();
    $("account-usage").replaceChildren();
    clearMetrics();
    $("quota-fields").replaceChildren();
    $("selected-email").textContent = "";
    $("selected-id").textContent = "";
    $("dashboard").hidden = true;
    $("refresh").disabled = true;
    notice("Administrator session closed. Sign in again and reload.", true);
}});

function node(tag, value, className) {
    const element = document.createElement(tag);
    if (value !== undefined) element.textContent = String(value);
    if (className) element.className = className;
    return element;
}
function notice(value, error = false) {
    $("status").textContent = value;
    $("status").dataset.error = String(error);
}
function number(value) {
    if (!Number.isSafeInteger(value) || value < 0) throw new Error("Invalid numeric report.");
    return value.toLocaleString();
}
function dollars(value) {
    if (!Number.isSafeInteger(value) || value < 0) throw new Error("Invalid cost report.");
    return (value / 1e6).toLocaleString("en-US", {
        style: "currency", currency: "USD", maximumFractionDigits: 4
    });
}
function stamp(value) {
    return new Date(value * 1000).toLocaleString();
}
function row(values) {
    const tr = node("tr");
    for (const value of values) tr.append(node("td", value));
    return tr;
}
async function request(path, payload) {
    const options = payload === undefined ? {} : {
        method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(payload)
    };
    const response = await workspace.request(path, options);
    if (response.status === 403) {
        workspace.invalidate();
        throw new Error("Administrator access unavailable.");
    }
    if (!response.ok) throw new Error("Operation failed (" + response.status + ").");
    const value = await response.json();
    await workspace.verify();
    if (workspace.closed) throw new Error("Session closed.");
    return value;
}
function setBusy(value) {
    busy = value;
    for (const control of document.querySelectorAll("button,input")) {
        control.disabled = value || workspace.closed;
    }
}
async function operation(fn) {
    if (busy || workspace.closed) return;
    setBusy(true);
    try {
        await fn();
    } catch (error) {
        if (!workspace.closed) notice(error.message || "Request failed.", true);
    } finally {
        setBusy(false);
    }
}
function renderOverview(value) {
    defaults = value.quota_defaults;
    const accounts = value.accounts;
    if (selected && !accounts.some(account => account.id === selected.id)) {
        selected = null;
        $("account-detail").hidden = true;
        $("account-usage").replaceChildren();
        $("quota-fields").replaceChildren();
        $("selected-email").textContent = "";
        $("selected-id").textContent = "";
    }
    const usage = value.usage.monthly;
    $("active-count").textContent = number(accounts.filter(a => a.status === "active").length);
    $("suspended-count").textContent = number(accounts.filter(a => a.status !== "active").length);
    $("cloud-count").textContent = number(usage.cloud_calls);
    $("global-cost").textContent = dollars(usage.estimated_microusd) + " / " + dollars(value.usage.global_budget_microusd);
    $("usage-note").textContent = "UTC month " + value.usage.month_utc + " · " +
        number(usage.accounted_tokens) + " accounted tokens · " +
        number(usage.uncertain_calls) + " unconfirmed calls. Estimates, not invoices or guaranteed billing caps.";
    const list = $("accounts");
    list.replaceChildren();
    for (const account of accounts) {
        if (!/^[a-f0-9]{32}$/.test(account.id)) throw new Error("Invalid account identifier.");
        const tr = row([account.email, account.role, account.status, stamp(account.created_at)]);
        const td = node("td");
        const button = node("button", "Manage");
        button.type = "button";
        button.addEventListener("click", () => operation(() => selectAccount(account.id)));
        td.append(button);
        tr.append(td);
        list.append(tr);
    }
}
const operationLabels = {
    health: "Health", chat: "Chat", chat_stream: "Chat streaming",
    vision: "Image analysis", documents: "Documents", search: "Search",
    ask: "Document answer", ask_stream: "Document streaming", other_api: "Other API"
};
const modeLabels = {
    general: "General", documents: "Documents", web: "Web research",
    combined: "Combined", research: "Deep research", research_library: "Saved research",
    agent: "Computation", agent_native: "Native tools", agent_mcp: "MCP tools"
};
const routingLabels = {
    document_selection: "Selected document", document_intent: "Document request",
    mcp_intent: "Unit conversion", computation_intent: "Calculation", web_intent: "Web request",
    general_default: "General request", agent_followup: "Agent follow-up"
};
const toolLabels = {
    calculate: "Calculator", describe_numbers: "Statistics", convert_units: "MCP unit converter"
};
function clearMetrics() {
    $("performance-data").hidden = true;
    $("performance-status").textContent = "";
    $("performance-uptime").textContent = "";
    for (const id of ["performance-count", "performance-success", "performance-errors", "performance-limited"]) {
        $(id).textContent = "—";
    }
    $("performance-chat").textContent = "";
    for (const id of ["performance-routes", "performance-agents", "performance-tools",
        "performance-routing", "performance-chat-modes"]) $(id).replaceChildren();
}
function ms(value) {
    if (value === null) return "—";
    if (!Number.isFinite(value) || value < 0) throw new Error("Invalid latency.");
    return value.toLocaleString(undefined, {maximumFractionDigits: 1}) + " ms";
}
function renderMetrics(value) {
    clearMetrics();
    if (value.schema_version !== 1 || value.scope !== "process") {
        throw new Error("Unsupported metrics report.");
    }
    const totals = {requests: 0, success: 0, errors: 0, limited: 0};
    const routes = $("performance-routes");
    for (const [key, label] of Object.entries(operationLabels)) {
        const item = value.http[key];
        const outcomes = item.outcomes;
        const count = number(item.requests);
        const errors = outcomes["4xx"] + outcomes["5xx"] + outcomes.incomplete;
        totals.requests += item.requests;
        totals.success += outcomes["2xx"];
        totals.errors += errors;
        totals.limited += item.rate_limited;
        const percentile = item.p95_upper_ms === null
            ? (item.requests ? "> 60,000 ms" : "—") : "≤ " + ms(item.p95_upper_ms);
        routes.append(row([label, count, number(outcomes["4xx"]), number(outcomes["5xx"]),
            number(outcomes.incomplete), ms(item.mean_ms), percentile, ms(item.max_ms)]));
    }
    $("performance-count").textContent = number(totals.requests);
    $("performance-success").textContent = number(totals.success);
    $("performance-errors").textContent = number(totals.errors);
    $("performance-limited").textContent = number(totals.limited);
    $("performance-uptime").textContent = "Process uptime: " + number(Math.floor(value.uptime_seconds / 60)) + " min";
    $("performance-chat").textContent = "Chat streaming application errors: " +
        number(value.chat_stream_errors) + " (may occur within HTTP 200 streams).";
    for (const key of ["agent", "agent_native", "agent_mcp"]) {
        const item = value.agent[key];
        $("performance-agents").append(row([modeLabels[key], number(item.results),
            number(item.model_calls), number(item.tool_attempts)]));
    }
    for (const [key, label] of Object.entries(toolLabels)) {
        const item = value.tools[key];
        $("performance-tools").append(row([label, number(item.completed), number(item.rejected)]));
    }
    for (const [key, label] of Object.entries(routingLabels)) {
        $("performance-routing").append(node("dt", label), node("dd", number(value.routing[key])));
    }
    for (const [key, label] of Object.entries(modeLabels)) {
        const item = value.chat[key];
        $("performance-chat-modes").append(row([label, number(item.answered), number(item.not_answered)]));
    }
    $("performance-status").textContent = "Latency includes both successful and unsuccessful HTTP requests.";
    $("performance-data").hidden = false;
}
async function loadMetrics() {
    try {
        renderMetrics(await request("/api/v1/admin/metrics"));
    } catch (error) {
        clearMetrics();
        if (!workspace.closed) $("performance-status").textContent = "Operational metrics unavailable. Refresh to retry.";
        if (workspace.closed) throw error;
    }
}

function renderAccount(value) {
    const account = value.account;
    selected = account;
    $("selected-email").textContent = account.email;
    $("selected-id").textContent = account.id;
    $("selected-status").textContent = account.role + " · " + account.status;
    const usage = value.usage;
    const values = [
        ["Requests today / month", number(usage.daily.requests) + " / " + number(usage.monthly.requests)],
        ["Research today / month", number(usage.daily.deep_research) + " / " + number(usage.monthly.deep_research)],
        ["Cloud calls today / month", number(usage.daily.cloud_calls) + " / " + number(usage.monthly.cloud_calls)],
        ["Accounted tokens this month", number(usage.monthly.accounted_tokens)],
        ["Estimated monthly cost", dollars(usage.monthly.estimated_microusd) + " / " + dollars(usage.limits.account_budget_microusd)],
        ["Unconfirmed cloud calls", number(usage.monthly.uncertain_calls)]
    ];
    const metrics = $("account-usage");
    metrics.replaceChildren();
    for (const [label, value] of values) metrics.append(node("dt", label), node("dd", value));
    const manageable = account.role === "user" && account.status !== "deleting";
    $("actions").hidden = !manageable;
    $("activate").hidden = account.status === "active";
    $("suspend").hidden = account.status !== "active";
    const fields = $("quota-fields");
    fields.replaceChildren();
    if (manageable) {
        for (const [key, labelText] of Object.entries(labels)) {
            const label = node("label", labelText);
            const input = node("input");
            input.type = "number";
            input.name = key;
            input.min = "1";
            input.max = String(defaults[key]);
            input.step = "1";
            input.placeholder = "Default: " + number(defaults[key]);
            input.value = account.quotas[key] === undefined ? "" : String(Math.min(account.quotas[key], defaults[key]));
            label.append(input);
            fields.append(label);
        }
    }
    $("account-detail").hidden = false;
}
async function selectAccount(id) {
    $("account-detail").hidden = true;
    renderAccount(await request("/api/v1/admin/accounts/" + id));
    notice("Account details loaded.");
}
async function loadAudit(older = false) {
    const path = "/api/v1/admin/audit" + (older && auditBefore !== null ? "?before=" + auditBefore : "");
    const value = await request(path);
    const list = $("audit");
    if (!older) list.replaceChildren();
    for (const event of value.events) {
        list.append(row([stamp(event.created_at), event.action, event.actor_id, event.target_id, JSON.stringify(event.detail)]));
    }
    auditBefore = value.events.length ? value.events.at(-1).id : null;
    $("older").hidden = value.events.length < 100;
}
async function refresh() {
    renderOverview(await request("/api/v1/admin/overview"));
    await loadMetrics();
    if (selected) await selectAccount(selected.id);
    await loadAudit();
    $("dashboard").hidden = false;
    notice("Administration connected.");
}
async function change(action, quotas) {
    if (!selected || selected.role !== "user") return;
    const id = selected.id;
    const payload = quotas === undefined ? {action} : {action, quotas};
    await request("/api/v1/admin/accounts/" + id + "/controls", payload);
    await refresh();
    notice("Account updated.");
}

$("refresh").addEventListener("click", () => operation(refresh));
$("older").addEventListener("click", () => operation(() => loadAudit(true)));
$("suspend").addEventListener("click", () => {
    if (selected && confirm("Suspend this account and revoke its current sessions?")) {
        operation(() => change("suspend"));
    }
});
$("activate").addEventListener("click", () => {
    if (selected && confirm("Allow this suspended account to sign in again?")) {
        operation(() => change("activate"));
    }
});
$("revoke").addEventListener("click", () => {
    if (selected && confirm("Revoke all sessions for this account?")) {
        operation(() => change("revoke_sessions"));
    }
});
$("quota-form").addEventListener("submit", event => {
    event.preventDefault();
    const quotas = {};
    for (const input of $("quota-fields").querySelectorAll("input")) {
        if (input.value !== "") {
            const value = Number(input.value);
            if (!Number.isSafeInteger(value) || value < 1 || value > defaults[input.name]) {
                notice("Enter a whole number within the deployment default.", true);
                return;
            }
            quotas[input.name] = value;
        }
    }
    operation(() => change("set_quotas", quotas));
});

async function verify() {
    if (workspace.closed || document.visibilityState !== "visible") return;
    try {
        await workspace.verify();
        const response = await workspace.request("/api/v1/admin/context");
        if (!response.ok) throw new Error("Administrator access lost.");
    } catch {
        workspace.invalidate();
    }
}
async function initialize() {
    try {
        if (!await workspace.initialize()) throw new Error("Private workspace required.");
        await request("/api/v1/admin/context");
        if (typeof BroadcastChannel !== "undefined") {
            const channel = new BroadcastChannel("nexusai-workspace-session");
            channel.onmessage = () => workspace.invalidate();
        }
        document.addEventListener("visibilitychange", verify);
        window.addEventListener("pageshow", event => { if (event.persisted) void verify(); });
        setInterval(verify, 10000);
        await operation(refresh);
    } catch {
        workspace.invalidate();
    }
}

void initialize();
