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
let accountRecords = [];
let activeView = "overview";
let selected = null;
let busy = false;
let auditBefore = null;
let registrationMode = null;
let invitationEpoch = 0;
const workspace = NexusWorkspace.createClient({onInvalid() {
    clearDashboard();
    $("account-search").value = "";
    $("account-role").value = "";
    $("account-state").value = "";
    for (const control of document.querySelectorAll("button,input,select")) control.disabled = true;
    $("refresh").disabled = true;
    notice("Administrator session closed. Sign in again and reload.", true);
}});

const views = ["overview", "accounts", "invitations", "operations", "audit"];

function showView(view, focus = true) {
    if (workspace.closed || $("dashboard").hidden || !views.includes(view)) return;
    if (activeView === "invitations" && view !== activeView) {
        const hadCode = !$("invitation-secret").hidden;
        clearInvitationCode();
        $("invitation-email").value = "";
        if (hadCode) invitationNotice("Code cleared. Revoke and reissue if a replacement is needed.");
    }
    activeView = view;
    for (const name of views) {
        const current = name === view;
        $("view-" + name).hidden = !current;
        if (current) $("nav-" + name).setAttribute("aria-current", "page");
        else $("nav-" + name).removeAttribute("aria-current");
    }
    if (focus) $("heading-" + view).focus();
}

for (const view of views) {
    $("nav-" + view).addEventListener("click", () => {
        if (!busy && !$("dashboard").hidden) showView(view);
    });
}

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
async function request(path, payload, expectedStatus) {
    const options = payload === undefined ? {} : {
        method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(payload)
    };
    const response = await workspace.request(path, options);
    if (response.status === 403) {
        workspace.invalidate();
        throw new Error("Administrator access unavailable.");
    }
    if (!response.ok) throw new Error("Operation failed (" + response.status + ").");
    if (expectedStatus !== undefined && response.status !== expectedStatus) {
        throw new Error("Unexpected response.");
    }
    const value = response.status === 204 ? null : await response.json();
    await workspace.verify();
    if (workspace.closed) throw new Error("Session closed.");
    return value;
}
function setBusy(value) {
    busy = value;
    for (const control of document.querySelectorAll("button,input,select")) {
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
function clearAccountDetail() {
    selected = null;
    $("account-detail").hidden = true;
    $("actions").hidden = true;
    $("account-usage").replaceChildren();
    $("quota-fields").replaceChildren();
    for (const id of ["selected-email", "selected-id", "selected-status"]) {
        $(id).textContent = "";
    }
}
function clearOverview() {
    clearAccountDetail();
    defaults = {};
    accountRecords = [];
    $("accounts").replaceChildren();
    $("account-results").textContent = "";
    $("account-empty").hidden = true;
    for (const id of ["active-count", "suspended-count", "cloud-count", "global-cost"]) {
        $(id).textContent = "—";
    }
    $("usage-note").textContent = "";
    $("budget-progress").value = 0;
    $("budget-progress").hidden = true;
    $("budget-note").textContent = "";
}
function clearDashboard() {
    $("dashboard").hidden = true;
    clearOverview();
    clearMetrics();
    clearInvitations();
    auditBefore = null;
    $("audit").replaceChildren();
    $("audit-results").textContent = "";
    $("older").hidden = true;
}
function validAccount(account) {
    return account && typeof account.id === "string" && /^[a-f0-9]{32}$/.test(account.id)
        && typeof account.email === "string" && account.email.length > 0 && account.email.length <= 254
        && ["user", "admin"].includes(account.role)
        && ["active", "suspended", "deleting"].includes(account.status)
        && Number.isSafeInteger(account.created_at) && account.created_at >= 0
        && account.created_at <= 8640000000000
        && account.quotas && typeof account.quotas === "object" && !Array.isArray(account.quotas)
        && Object.entries(account.quotas).every(([key, value]) =>
            Object.hasOwn(labels, key) && Number.isSafeInteger(value) && value >= 1);
}
function renderAccountList() {
    if (workspace.closed) return;
    const query = $("account-search").value.trim().toLowerCase();
    const role = $("account-role").value;
    const status = $("account-state").value;
    const accounts = accountRecords.filter(account =>
        (!query || account.email.toLowerCase().includes(query) || account.id.includes(query))
        && (!role || account.role === role) && (!status || account.status === status));
    const list = $("accounts");
    list.replaceChildren();
    $("account-results").textContent = number(accounts.length) + " of " +
        number(accountRecords.length) + " accounts";
    $("account-empty").hidden = accounts.length !== 0;
    for (const account of accounts) {
        const tr = row([account.email, account.role]);
        const state = node("td");
        const badge = node("span", account.status, "account-state");
        badge.dataset.state = account.status;
        state.append(badge);
        tr.append(state, node("td", stamp(account.created_at)));
        const td = node("td");
        const button = node("button", "Manage");
        button.type = "button";
        button.disabled = busy || workspace.closed;
        button.setAttribute("aria-label", "Manage " + account.email);
        button.addEventListener("click", () => operation(() => selectAccount(account.id, true)));
        td.append(button);
        tr.append(td);
        list.append(tr);
    }
}
function renderOverview(value) {
    if (!value || !Array.isArray(value.accounts) || value.accounts.length > 100
        || !value.accounts.every(validAccount)
        || new Set(value.accounts.map(account => account.id)).size !== value.accounts.length
        || !value.quota_defaults || !Object.keys(labels).every(key =>
            Number.isSafeInteger(value.quota_defaults[key]) && value.quota_defaults[key] >= 1)
        || typeof value.usage?.month_utc !== "string"
        || !/^\d{4}-\d{2}$/.test(value.usage.month_utc)
        || !Number.isSafeInteger(value.usage.global_budget_microusd)
        || value.usage.global_budget_microusd < 1) {
        clearOverview();
        throw new Error("Invalid deployment overview.");
    }
    const accounts = value.accounts;
    const usage = value.usage.monthly;
    const budget = value.usage.global_budget_microusd;
    let summary;
    try {
        summary = {
            active: number(accounts.filter(a => a.status === "active").length),
            suspended: number(accounts.filter(a => a.status !== "active").length),
            cloud: number(usage.cloud_calls),
            cost: dollars(usage.estimated_microusd) + " / " + dollars(budget),
            note: "UTC month " + value.usage.month_utc + " · " +
                number(usage.accounted_tokens) + " accounted tokens · " +
                number(usage.uncertain_calls) + " unconfirmed calls. Estimates, not invoices or guaranteed billing caps.",
            percentage: usage.estimated_microusd / budget * 100
        };
    } catch {
        clearOverview();
        throw new Error("Invalid deployment usage.");
    }
    defaults = value.quota_defaults;
    accountRecords = accounts;
    if (selected && !accounts.some(account => account.id === selected.id)) clearAccountDetail();
    $("active-count").textContent = summary.active;
    $("suspended-count").textContent = summary.suspended;
    $("cloud-count").textContent = summary.cloud;
    $("global-cost").textContent = summary.cost;
    $("usage-note").textContent = summary.note;
    $("budget-progress").value = Math.min(100, summary.percentage);
    $("budget-progress").hidden = false;
    $("budget-note").textContent = summary.percentage.toLocaleString(undefined, {
        maximumFractionDigits: 1
    }) + "% of configured estimate";
    renderAccountList();
}

$("account-search").addEventListener("input", renderAccountList);
$("account-role").addEventListener("change", renderAccountList);
$("account-state").addEventListener("change", renderAccountList);
$("close-account").addEventListener("click", () => {
    if (busy || workspace.closed) return;
    clearAccountDetail();
    $("heading-accounts").focus();
});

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
    $("summary-requests").textContent = "—";
    $("summary-runtime").textContent = "Operational metrics unavailable.";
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
    $("summary-requests").textContent = number(totals.requests) + " HTTP requests";
    $("summary-runtime").textContent = number(totals.errors) + " HTTP 4xx / 5xx / incomplete · " +
        number(totals.limited) + " rate limited";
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

const registrationLabels = {
    owner: "Owner-controlled registration",
    closed: "Registration closed",
    invitation: "Invitation-only registration",
};
function invitationNotice(message, error = false) {
    $("invitation-status").textContent = message;
    $("invitation-status").dataset.error = String(error);
}
function clearInvitationCode() {
    invitationEpoch++;
    $("issued-code").value = "";
    $("invitation-secret").hidden = true;
}
function clearInvitations() {
    clearInvitationCode();
    registrationMode = null;
    $("invitation-email").value = "";
    $("invitation-data").hidden = true;
    $("invitation-form").hidden = true;
    $("registration-mode").textContent = "";
    $("summary-mode").textContent = "Unavailable";
    $("summary-invitations").textContent = "Outstanding invitations unavailable.";
    $("invitations").replaceChildren();
    $("invitation-empty").hidden = true;
    invitationNotice("");
}
function validInvitation(value) {
    return value && typeof value.id === "string" && /^[a-f0-9]{32}$/.test(value.id)
        && typeof value.email === "string" && value.email.length > 0 && value.email.length <= 254
        && Number.isSafeInteger(value.created_at) && value.created_at >= 0
        && Number.isSafeInteger(value.expires_at) && value.expires_at > value.created_at
        && value.expires_at <= 8640000000000;
}
function renderInvitations(value) {
    if (!value || !Object.hasOwn(registrationLabels, value.registration_mode)
        || !Array.isArray(value.invitations) || value.invitations.length > 100
        || !value.invitations.every(validInvitation)
        || new Set(value.invitations.map(item => item.id)).size !== value.invitations.length) {
        clearInvitations();
        throw new Error("Invalid invitation report.");
    }
    registrationMode = value.registration_mode;
    $("registration-mode").textContent = registrationLabels[registrationMode] +
        ". Private owner access remains required.";
    $("summary-mode").textContent = registrationLabels[registrationMode];
    const count = value.invitations.length;
    $("summary-invitations").textContent = number(count) + " outstanding invitation" + (count === 1 ? "" : "s");
    $("invitation-form").hidden = registrationMode !== "invitation";
    $("invitation-empty").hidden = value.invitations.length !== 0;
    const list = $("invitations");
    list.replaceChildren();
    for (const item of value.invitations) {
        const tr = row([item.email, stamp(item.created_at), stamp(item.expires_at)]);
        const td = node("td");
        const button = node("button", "Revoke");
        button.type = "button";
        button.className = "danger";
        button.disabled = busy || workspace.closed;
        button.setAttribute("aria-label", "Revoke invitation for " + item.email);
        button.addEventListener("click", () => {
            if (!busy && !workspace.closed && confirm("Revoke this invitation and any pending registration proof?")) {
                void operation(() => revokeInvitation(item.id));
            }
        });
        td.append(button);
        tr.append(td);
        list.append(tr);
    }
    $("invitation-data").hidden = false;
    invitationNotice("");
}
async function loadInvitations() {
    try {
        renderInvitations(await request("/api/v1/admin/invitations"));
    } catch (error) {
        clearInvitations();
        if (workspace.closed) throw error;
        invitationNotice("Registration controls unavailable. Refresh to retry.", true);
    }
}
async function issueInvitation() {
    clearInvitationCode();
    const epoch = invitationEpoch;
    const email = $("invitation-email").value.trim();
    try {
        const value = await request("/api/v1/admin/invitations", {email}, 201);
        if (!value || !validInvitation(value.invitation)
            || typeof value.code !== "string" || !/^[A-Za-z0-9_-]{43}$/.test(value.code)) {
            throw new Error("Invalid issue response.");
        }
        $("invitation-email").value = "";
        await loadInvitations();
        if (epoch === invitationEpoch && !workspace.closed && activeView === "invitations"
            && document.visibilityState === "visible") {
            $("issued-code").value = value.code;
            $("invitation-secret").hidden = false;
            invitationNotice("Invitation issued. Copy the code before leaving this page.");
        } else if (!workspace.closed) {
            invitationNotice("Invitation issued; code unavailable. Refresh, revoke and reissue if needed.", true);
        }
    } catch {
        if (!workspace.closed) {
            await loadInvitations();
            invitationNotice("Invitation issue could not be confirmed. Refresh the list before retrying.", true);
        }
    }
}
async function revokeInvitation(id) {
    clearInvitationCode();
    try {
        await request("/api/v1/admin/invitations/" + id + "/revoke", {}, 204);
        await loadInvitations();
        if (!$("invitation-data").hidden) invitationNotice("Invitation revoked.");
    } catch {
        if (!workspace.closed) {
            await loadInvitations();
            invitationNotice("Revocation could not be confirmed. Refresh before retrying.", true);
        }
    }
}
$("invitation-form").addEventListener("submit", event => {
    event.preventDefault();
    if (!busy && !workspace.closed && activeView === "invitations" && registrationMode === "invitation") {
        void operation(issueInvitation);
    }
});
$("clear-invitation").addEventListener("click", () => {
    if (busy || workspace.closed || $("invitation-secret").hidden) return;
    clearInvitationCode();
    invitationNotice("Code cleared. Revoke and reissue if a replacement is needed.");
});

function renderAccount(value, expectedId) {
    const account = value?.account;
    if (!validAccount(account) || account.id !== expectedId || value?.usage?.enabled !== true) {
        throw new Error("Invalid account detail.");
    }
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
    selected = account;
    $("selected-email").textContent = account.email;
    $("selected-id").textContent = account.id;
    $("selected-status").textContent = account.role + " · " + account.status;
    $("account-detail").hidden = false;
}
async function selectAccount(id, focus = false) {
    clearAccountDetail();
    try {
        if (!accountRecords.some(account => account.id === id)) throw new Error("Account unavailable.");
        renderAccount(await request("/api/v1/admin/accounts/" + id), id);
        if (focus) $("selected-email").focus();
        notice("Account details loaded.");
    } catch (error) {
        clearAccountDetail();
        throw error;
    }
}
async function loadAudit(older = false) {
    if (older && (auditBefore === null || $("older").hidden)) return;
    const before = older ? auditBefore : null;
    const path = "/api/v1/admin/audit" + (before !== null ? "?before=" + before : "");
    const value = await request(path);
    if (!Array.isArray(value?.events) || value.events.length > 100 ||
        !value.events.every((event, index, events) =>
            event && Number.isSafeInteger(event.id) && event.id > 0 &&
            (before === null || event.id < before) && (!index || event.id < events[index - 1].id) &&
            Number.isSafeInteger(event.created_at) && event.created_at >= 0 &&
            event.created_at <= 8640000000000 && typeof event.action === "string" &&
            typeof event.actor_id === "string" && typeof event.target_id === "string" &&
            event.detail && typeof event.detail === "object" && !Array.isArray(event.detail))) {
        throw new Error("Invalid audit report.");
    }
    const rows = value.events.map(event => row([stamp(event.created_at), event.action,
        event.actor_id, event.target_id, JSON.stringify(event.detail)]));
    const list = $("audit");
    if (!older) list.replaceChildren();
    list.append(...rows);
    auditBefore = value.events.length ? value.events.at(-1).id : null;
    $("older").hidden = value.events.length < 100;
    const count = list.children.length;
    $("audit-results").textContent = count ? number(count) + " event" + (count === 1 ? "" : "s") + " loaded" : "No audit events recorded.";
}
async function refresh() {
    clearInvitations();
    notice("Refreshing administration…");
    try {
        renderOverview(await request("/api/v1/admin/overview"));
        await loadMetrics();
        if (selected) await selectAccount(selected.id);
        await loadAudit();
        await loadInvitations();
        if (workspace.closed) throw new Error("Session closed.");
        $("dashboard").hidden = false;
        showView(activeView, false);
        const unavailable = $("performance-data").hidden || $("invitation-data").hidden;
        notice(unavailable ? "Administration connected. Some reports are unavailable." :
            "Administration connected.", unavailable);
    } catch (error) {
        clearDashboard();
        throw error;
    }
}
async function change(action, quotas) {
    if (!selected || selected.role !== "user" || selected.status === "deleting" || workspace.closed) return;
    const id = selected.id;
    const payload = quotas === undefined ? {action} : {action, quotas};
    await request("/api/v1/admin/accounts/" + id + "/controls", payload);
    await refresh();
    const unavailable = $("performance-data").hidden || $("invitation-data").hidden;
    notice(unavailable ? "Account updated. Some reports are unavailable." : "Account updated.", unavailable);
}

$("refresh").addEventListener("click", () => operation(refresh));
$("older").addEventListener("click", () => operation(() => loadAudit(true)));
$("suspend").addEventListener("click", () => {
    if (!busy && !workspace.closed && selected && confirm("Suspend this account and revoke its current sessions?")) {
        operation(() => change("suspend"));
    }
});
$("activate").addEventListener("click", () => {
    if (!busy && !workspace.closed && selected && confirm("Allow this suspended account to sign in again?")) {
        operation(() => change("activate"));
    }
});
$("revoke").addEventListener("click", () => {
    if (!busy && !workspace.closed && selected && confirm("Revoke all sessions for this account?")) {
        operation(() => change("revoke_sessions"));
    }
});
$("quota-form").addEventListener("submit", event => {
    event.preventDefault();
    if (busy || workspace.closed || !selected || $("actions").hidden) return;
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
        document.addEventListener("visibilitychange", () => {
            if (document.visibilityState !== "visible") clearInvitationCode();
            else void verify();
        });
        window.addEventListener("pagehide", () => workspace.invalidate());
        window.addEventListener("pageshow", event => { if (event.persisted) window.location.reload(); });
        setInterval(verify, 10000);
        await operation(refresh);
    } catch {
        workspace.invalidate();
    }
}

void initialize();
