"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");

function dashboard(responses = []) {
    const elements = new Map();
    let focused = null;
    const element = (tag = "") => ({
        tag, textContent: "", value: "", children: [], dataset: {}, hidden: false, disabled: false,
        attributes: {}, listeners: {},
        append(...children) { this.children.push(...children); },
        replaceChildren(...children) { this.children = children; },
        addEventListener(name, callback) { this.listeners[name] = callback; },
        setAttribute(key, value) { this.attributes[key] = value; },
        removeAttribute(key) { delete this.attributes[key]; },
        focus() { focused = this; },
        click() { if (!this.disabled) return this.listeners.click?.(); },
        querySelectorAll(selector) {
            return this.children.flatMap(child => [
                ...(child.tag === selector ? [child] : []), ...child.querySelectorAll(selector)
            ]);
        }
    });
    const get = id => {
        if (!elements.has(id)) elements.set(id, element());
        return elements.get(id);
    };
    let invalidate;
    const calls = [];
    const client = {
        initialize: () => new Promise(() => {}),
        closed: false,
        verify: async () => { if (client.closed) throw new Error("Closed"); },
        request: async (url, options) => {
            calls.push({url, options});
            assert.ok(responses.length, "Unexpected request");
            const result = await responses.shift();
            return {ok: result.status >= 200 && result.status < 300, status: result.status,
                json: async () => result.data};
        },
        invalidate() { client.closed = true; invalidate(); }
    };
    const context = vm.createContext({
        document: {getElementById: get, createElement: element, visibilityState: "visible",
            querySelectorAll: () => [...elements.values()]},
        confirm: () => true,
        NexusWorkspace: {
            createClient({onInvalid}) {
                invalidate = onInvalid;
                return client;
            }
        }
    });
    const script = fs.readFileSync(path.join(
        __dirname, "../../src/nexusai/api/web/admin.js"
    ), "utf8");
    vm.runInContext(script, context);
    const report = vm.runInContext(`({
        schema_version: 1, scope: "process", uptime_seconds: 60,
        chat_stream_errors: 1,
        http: Object.fromEntries(Object.keys(operationLabels).map(key => [key, {
            requests: key === "chat" ? 2 : 0,
            outcomes: {"2xx": key === "chat" ? 1 : 0, "4xx": key === "chat" ? 1 : 0,
                "5xx": 0, incomplete: 0},
            rate_limited: key === "chat" ? 1 : 0,
            mean_ms: key === "chat" ? 100 : null,
            max_ms: key === "chat" ? 200 : null,
            p95_upper_ms: key === "chat" ? 250 : null
        }])),
        agent: Object.fromEntries(["agent", "agent_native", "agent_mcp"].map(key => [key, {
            results: 0, model_calls: 0, tool_attempts: 0
        }])),
        tools: Object.fromEntries(Object.keys(toolLabels).map(key => [key, {
            completed: 0, rejected: 0
        }])),
        routing: Object.fromEntries(Object.keys(routingLabels).map(key => [key, 0])),
        chat: Object.fromEntries(Object.keys(modeLabels).map(key => [key, {
            answered: 0, not_answered: 0
        }]))
    })`, context);
    return {get, report, invalidate: () => client.invalidate(), calls,
        get focused() { return focused; },
        enqueue(...items) { responses.push(...items); },
        evaluate: expression => vm.runInContext(expression, context),
        render: value => {
        context.report = value;
        vm.runInContext("renderMetrics(report)", context);
    }};
}

test("renders aggregates and clears all metrics on session invalidation", () => {
    const ui = dashboard();
    ui.render(ui.report);
    assert.equal(ui.get("performance-data").hidden, false);
    assert.equal(ui.get("performance-count").textContent, "2");
    assert.equal(ui.get("performance-success").textContent, "1");
    assert.equal(ui.get("performance-limited").textContent, "1");
    assert.equal(ui.get("performance-errors").textContent, "1");
    assert.equal(ui.get("performance-routes").children.length, 9);
    assert.match(ui.get("performance-chat").textContent, /1 .*HTTP 200/);
    ui.invalidate();
    assert.equal(ui.get("performance-data").hidden, true);
    assert.equal(ui.get("performance-count").textContent, "—");
    assert.equal(ui.get("performance-routes").children.length, 0);
    assert.equal(ui.get("performance-chat").textContent, "");
});

test("unsupported report clears the previous snapshot", () => {
    const ui = dashboard();
    ui.render(ui.report);
    assert.throws(() => ui.render({...ui.report, schema_version: 2}), /Unsupported/);
    assert.equal(ui.get("performance-data").hidden, true);
    assert.equal(ui.get("performance-routes").children.length, 0);
});

const invitation = {
    id: "a".repeat(32), email: "pilot@example.com", created_at: 100, expires_at: 200
};
const listing = {registration_mode: "invitation", invitations: [invitation]};
const code = "z".repeat(43);

test("registration policy controls issuance and renders invitation metadata as text", () => {
    const ui = dashboard();
    ui.evaluate('renderInvitations(' + JSON.stringify(listing) + ')');
    assert.equal(ui.get("invitation-form").hidden, false);
    assert.equal(ui.get("invitations").children[0].children[0].textContent, invitation.email);
    ui.evaluate('renderInvitations(' + JSON.stringify({...listing, registration_mode: "closed"}) + ')');
    assert.equal(ui.get("invitation-form").hidden, true);
    assert.equal(ui.get("invitations").children.length, 1);
    assert.throws(() => ui.evaluate('renderInvitations(' +
        JSON.stringify({...listing, invitations: [{...invitation, id: "../other"}]}) + ')'), /Invalid/);
    assert.equal(ui.get("invitation-data").hidden, true);
    assert.equal(ui.get("invitations").children.length, 0);
});

test("issue sends only email and shows one-time code until cleared", async () => {
    const ui = dashboard([{status: 201, data: {invitation, code}}, {status: 200, data: listing}]);
    ui.get("invitation-email").value = invitation.email;
    await ui.evaluate('showView("invitations", false); issueInvitation()');
    assert.equal(ui.calls[0].url, "/api/v1/admin/invitations");
    assert.deepEqual(JSON.parse(ui.calls[0].options.body), {email: invitation.email});
    assert.equal(ui.get("issued-code").value, code);
    assert.equal(ui.get("invitation-secret").hidden, false);
    ui.evaluate("clearInvitationCode()");
    assert.equal(ui.get("issued-code").value, "");
    assert.equal(ui.get("invitation-secret").hidden, true);
});

test("invalidation clears one-time code and invitation metadata", async () => {
    const ui = dashboard([{status: 201, data: {invitation, code}}, {status: 200, data: listing}]);
    await ui.evaluate('showView("invitations", false); issueInvitation()');
    ui.invalidate();
    assert.equal(ui.get("issued-code").value, "");
    assert.equal(ui.get("invitation-data").hidden, true);
    assert.equal(ui.get("invitations").children.length, 0);
});

test("a late issue response cannot reveal a code after session loss", async () => {
    let resolve;
    const ui = dashboard([new Promise(done => { resolve = done; })]);
    const action = ui.evaluate('showView("invitations", false); issueInvitation()');
    ui.invalidate();
    resolve({status: 201, data: {invitation, code}});
    await action;
    assert.equal(ui.get("issued-code").value, "");
    assert.equal(ui.get("invitation-secret").hidden, true);
});

test("revocation uses the identifier and verifies the 204 without JSON", async () => {
    const ui = dashboard([{status: 204}, {status: 200, data: {...listing, invitations: []}}]);
    await ui.evaluate('revokeInvitation("' + invitation.id + '")');
    assert.equal(ui.calls[0].url, "/api/v1/admin/invitations/" + invitation.id + "/revoke");
    assert.equal(ui.calls[0].options.method, "POST");
    assert.equal(ui.get("invitation-empty").hidden, false);
    assert.equal(ui.get("invitation-status").textContent, "Invitation revoked.");
});

test("malformed issue receipt never reveals a code", async () => {
    const ui = dashboard([{status: 201, data: {invitation, code: "invalid"}}, {status: 200, data: listing}]);
    await ui.evaluate('showView("invitations", false); issueInvitation()');
    assert.equal(ui.get("issued-code").value, "");
    assert.equal(ui.get("invitation-secret").hidden, true);
    assert.match(ui.get("invitation-status").textContent, /could not be confirmed/);
});

test("clearing while issuance is in flight suppresses the late receipt", async () => {
    let resolve;
    const ui = dashboard([new Promise(done => { resolve = done; }), {status: 200, data: listing}]);
    const action = ui.evaluate('showView("invitations", false); issueInvitation()');
    ui.evaluate("clearInvitationCode()");
    resolve({status: 201, data: {invitation, code}});
    await action;
    assert.equal(ui.get("issued-code").value, "");
    assert.equal(ui.get("invitation-secret").hidden, true);
    assert.match(ui.get("invitation-status").textContent, /code unavailable/);
});

const accountA = {
    id: "a".repeat(32), email: "owner@example.com", role: "admin",
    status: "active", created_at: 100, quotas: {}
};
const accountB = {
    id: "b".repeat(32), email: "research@example.com", role: "user",
    status: "active", created_at: 200, quotas: {usage_requests_per_day: 5}
};
const accountC = {
    id: "c".repeat(32), email: "student@example.com", role: "user",
    status: "suspended", created_at: 300, quotas: {}
};

function overview(ui, accounts = [accountA, accountB, accountC]) {
    const quota_defaults = ui.evaluate("Object.fromEntries(Object.keys(labels).map(key => [key, 100]))");
    return {accounts, quota_defaults, usage: {
        month_utc: "2026-12", global_budget_microusd: 8000000,
        monthly: {estimated_microusd: 2000000, cloud_calls: 14, accounted_tokens: 2000, uncertain_calls: 1}
    }};
}

function accountDetail(account = accountB) {
    return {account, usage: {enabled: true,
        daily: {requests: 1, deep_research: 0, cloud_calls: 1},
        monthly: {requests: 3, deep_research: 0, cloud_calls: 2,
            accounted_tokens: 200, estimated_microusd: 1000, uncertain_calls: 0},
        limits: {account_budget_microusd: 8000000}
    }};
}

function displayOverview(ui, value = overview(ui)) {
    ui.evaluate("renderOverview(" + JSON.stringify(value) + ")");
}

function refreshReports(ui, {metricsStatus = 200, invitationsStatus = 200} = {}) {
    ui.enqueue(
        {status: 200, data: overview(ui)},
        {status: metricsStatus, data: ui.report},
        {status: 200, data: {events: []}},
        {status: invitationsStatus, data: listing}
    );
}

test("administration markup starts closed with unique labelled section controls", () => {
    const html = fs.readFileSync(path.join(__dirname, "../../src/nexusai/api/web/admin.html"), "utf8");
    const ids = [...html.matchAll(/\bid="([^"]+)"/g)].map(match => match[1]);
    assert.equal(new Set(ids).size, ids.length);
    assert.match(html, /id="dashboard"[^>]*\bhidden\b/);
    for (const view of ["overview", "accounts", "invitations", "operations", "audit"]) {
        assert.match(html, new RegExp('id="nav-' + view + '"[^>]*aria-controls="view-' + view + '"'));
        assert.match(html, new RegExp('id="view-' + view + '"[^>]*aria-labelledby="heading-' + view + '"'));
        if (view !== "overview") assert.match(html, new RegExp('id="view-' + view + '"[^>]*hidden'));
    }
    assert.doesNotMatch(html, /<script[^>]+src="(?!\/)|\sonclick=/i);
});

test("navigation uses local view state and focuses the current section", () => {
    const ui = dashboard();
    ui.evaluate('showView("overview", false)');
    ui.get("nav-accounts").click();
    assert.equal(ui.get("view-overview").hidden, true);
    assert.equal(ui.get("view-accounts").hidden, false);
    assert.equal(ui.get("nav-accounts").attributes["aria-current"], "page");
    assert.equal(ui.get("nav-overview").attributes["aria-current"], undefined);
    assert.equal(ui.focused, ui.get("heading-accounts"));
    ui.get("nav-operations").click();
    assert.equal(ui.get("view-accounts").hidden, true);
    assert.equal(ui.get("view-operations").hidden, false);
    assert.equal(ui.calls.length, 0);
});

test("section navigation clears an invitation receipt and pending mailbox", async () => {
    const ui = dashboard([{status: 201, data: {invitation, code}}, {status: 200, data: listing}]);
    ui.evaluate('showView("invitations", false)');
    await ui.evaluate("issueInvitation()");
    ui.get("invitation-email").value = "another@example.com";
    assert.equal(ui.get("issued-code").value, code);
    ui.get("nav-accounts").click();
    assert.equal(ui.get("issued-code").value, "");
    assert.equal(ui.get("invitation-email").value, "");
    assert.equal(ui.get("invitation-secret").hidden, true);
    assert.equal(ui.get("view-invitations").hidden, true);
    ui.get("nav-invitations").click();
    assert.equal(ui.get("issued-code").value, "");
});

test("leaving invitations suppresses an in-flight receipt even if its view returns", async () => {
    let resolve;
    const ui = dashboard([new Promise(done => { resolve = done; }), {status: 200, data: listing}]);
    const pending = ui.evaluate('showView("invitations", false); issueInvitation()');
    ui.evaluate('showView("accounts", false); showView("invitations", false)');
    resolve({status: 201, data: {invitation, code}});
    await pending;
    assert.equal(ui.get("issued-code").value, "");
    assert.equal(ui.get("invitation-secret").hidden, true);
});

test("overview uses measured totals and a bounded budget indicator", () => {
    const ui = dashboard();
    displayOverview(ui);
    assert.equal(ui.get("active-count").textContent, "2");
    assert.equal(ui.get("suspended-count").textContent, "1");
    assert.equal(ui.get("cloud-count").textContent, "14");
    assert.equal(ui.get("global-cost").textContent, "$2.00 / $8.00");
    assert.equal(ui.get("budget-progress").value, 25);
    assert.equal(ui.get("budget-progress").hidden, false);
    assert.match(ui.get("usage-note").textContent, /not invoices/);
    const over = overview(ui);
    over.usage.monthly.estimated_microusd = 16000000;
    displayOverview(ui, over);
    assert.equal(ui.get("budget-progress").value, 100);
    assert.match(ui.get("budget-note").textContent, /200%/);
    ui.render(ui.report);
    assert.equal(ui.get("summary-requests").textContent, "2 HTTP requests");
    ui.evaluate("renderInvitations(" + JSON.stringify(listing) + ")");
    assert.match(ui.get("summary-mode").textContent, /Invitation-only/);
    assert.equal(ui.get("summary-invitations").textContent, "1 outstanding invitation");
});

test("account search and role/status filters are local and preserve deployment totals", () => {
    const ui = dashboard();
    displayOverview(ui);
    assert.equal(ui.get("accounts").children.length, 3);
    ui.get("account-search").value = "RESEARCH";
    ui.get("account-search").listeners.input();
    assert.equal(ui.get("accounts").children.length, 1);
    assert.equal(ui.get("accounts").children[0].children[0].textContent, accountB.email);
    ui.get("account-search").value = "";
    ui.get("account-role").value = "user";
    ui.get("account-state").value = "suspended";
    ui.get("account-state").listeners.change();
    assert.equal(ui.get("accounts").children[0].children[0].textContent, accountC.email);
    assert.equal(ui.get("account-results").textContent, "1 of 3 accounts");
    ui.get("account-search").value = "nonexistent";
    ui.get("account-search").listeners.input();
    assert.equal(ui.get("account-empty").hidden, false);
    assert.equal(ui.get("active-count").textContent, "2");
    assert.equal(ui.calls.length, 0);
});

test("account detail retains restrictions and can be closed without API mutation", async () => {
    const ui = dashboard([{status: 200, data: accountDetail(accountB)}, {status: 200, data: accountDetail(accountA)}]);
    displayOverview(ui);
    ui.get("nav-accounts").click();
    await ui.evaluate('selectAccount("' + accountB.id + '", true)');
    assert.equal(ui.get("account-detail").hidden, false);
    assert.equal(ui.get("actions").hidden, false);
    assert.equal(ui.get("selected-email").textContent, accountB.email);
    assert.equal(ui.focused, ui.get("selected-email"));
    assert.equal(ui.get("quota-fields").children.length, 9);
    assert.equal(ui.get("quota-fields").children[0].children[0].value, "5");
    assert.equal(ui.get("quota-fields").children[0].children[0].max, "100");
    await ui.evaluate('selectAccount("' + accountA.id + '")');
    assert.equal(ui.get("actions").hidden, true);
    assert.equal(ui.get("quota-fields").children.length, 0);
    ui.get("close-account").click();
    assert.equal(ui.get("account-detail").hidden, true);
    assert.equal(ui.get("selected-email").textContent, "");
    assert.equal(ui.calls.length, 2);
    assert.ok(ui.calls.every(call => !call.options.method));
});

test("a mismatched or failed account detail cannot retain management controls", async () => {
    const ui = dashboard([
        {status: 200, data: accountDetail(accountB)},
        {status: 200, data: accountDetail(accountB)}
    ]);
    displayOverview(ui);
    await ui.evaluate('selectAccount("' + accountB.id + '")');
    await assert.rejects(ui.evaluate('selectAccount("' + accountA.id + '")'), /Invalid account detail/);
    assert.equal(ui.get("account-detail").hidden, true);
    assert.equal(ui.get("actions").hidden, true);
    assert.equal(ui.get("quota-fields").children.length, 0);
    assert.equal(ui.get("selected-id").textContent, "");
    assert.equal(ui.evaluate("selected"), null);
});

test("invalid overview clears account data and prevents stale budget display", () => {
    const ui = dashboard();
    displayOverview(ui);
    const invalid = overview(ui, [{...accountA, id: "../invalid"}]);
    assert.throws(() => displayOverview(ui, invalid), /Invalid deployment overview/);
    assert.equal(ui.get("accounts").children.length, 0);
    assert.equal(ui.get("active-count").textContent, "—");
    assert.equal(ui.get("global-cost").textContent, "—");
    assert.equal(ui.get("budget-progress").hidden, true);
});

test("refresh preserves the current view and distinguishes unavailable reports from zero", async () => {
    const ui = dashboard();
    refreshReports(ui);
    await ui.evaluate("operation(refresh)");
    ui.get("nav-operations").click();
    assert.equal(ui.get("summary-requests").textContent, "2 HTTP requests");
    refreshReports(ui, {metricsStatus: 503, invitationsStatus: 503});
    await ui.evaluate("operation(refresh)");
    assert.equal(ui.get("dashboard").hidden, false);
    assert.equal(ui.get("view-operations").hidden, false);
    assert.equal(ui.get("performance-data").hidden, true);
    assert.equal(ui.get("summary-requests").textContent, "—");
    assert.equal(ui.get("summary-mode").textContent, "Unavailable");
    assert.match(ui.get("status").textContent, /Some reports are unavailable/);
    assert.equal(ui.get("status").dataset.error, "true");
});

test("failed full refresh discards the previous privileged snapshot", async () => {
    const ui = dashboard();
    refreshReports(ui);
    await ui.evaluate("operation(refresh)");
    ui.enqueue({status: 503});
    await ui.evaluate("operation(refresh)");
    assert.equal(ui.get("dashboard").hidden, true);
    assert.equal(ui.get("accounts").children.length, 0);
    assert.equal(ui.get("audit").children.length, 0);
    assert.equal(ui.get("global-cost").textContent, "—");
    assert.equal(ui.get("summary-mode").textContent, "Unavailable");
    assert.equal(ui.get("refresh").disabled, false);
});

test("session loss wipes every overview, catalogue, detail and audit field", async () => {
    const ui = dashboard();
    refreshReports(ui);
    await ui.evaluate("operation(refresh)");
    ui.enqueue({status: 200, data: accountDetail(accountB)});
    await ui.evaluate('selectAccount("' + accountB.id + '")');
    ui.get("account-search").value = "private search";
    ui.get("account-role").value = "user";
    ui.get("account-state").value = "active";
    ui.get("audit").append({textContent: "private metadata"});
    ui.invalidate();
    assert.equal(ui.get("dashboard").hidden, true);
    assert.equal(ui.get("global-cost").textContent, "—");
    assert.equal(ui.get("account-search").value, "");
    assert.equal(ui.get("account-role").value, "");
    assert.equal(ui.get("account-state").value, "");
    assert.equal(ui.get("accounts").children.length, 0);
    assert.equal(ui.get("audit").children.length, 0);
    assert.equal(ui.get("account-results").textContent, "");
    assert.equal(ui.get("selected-status").textContent, "");
    assert.equal(ui.get("quota-fields").children.length, 0);
    assert.equal(ui.get("summary-mode").textContent, "Unavailable");
    assert.equal(ui.get("summary-requests").textContent, "—");
    assert.equal(ui.get("refresh").disabled, true);
});

test("a late overview response cannot reopen the dashboard after invalidation", async () => {
    let resolve;
    const ui = dashboard([new Promise(done => { resolve = done; })]);
    const pending = ui.evaluate("operation(refresh)");
    ui.invalidate();
    resolve({status: 200, data: overview(ui)});
    await pending;
    assert.equal(ui.get("dashboard").hidden, true);
    assert.equal(ui.get("active-count").textContent, "—");
    assert.equal(ui.get("accounts").children.length, 0);
    assert.equal(ui.get("refresh").disabled, true);
});

test("account mutations use the selected user and refresh the verified detail", async () => {
    const ui = dashboard([{status: 200, data: accountDetail()}]);
    displayOverview(ui);
    await ui.evaluate('selectAccount("' + accountB.id + '")');
    const suspended = {...accountB, status: "suspended"};
    ui.enqueue(
        {status: 200, data: suspended},
        {status: 200, data: overview(ui, [accountA, suspended, accountC])},
        {status: 200, data: ui.report},
        {status: 200, data: accountDetail(suspended)},
        {status: 200, data: {events: []}},
        {status: 200, data: listing}
    );
    await ui.evaluate('operation(() => change("suspend"))');
    assert.equal(ui.calls[1].url, "/api/v1/admin/accounts/" + accountB.id + "/controls");
    assert.equal(ui.calls[1].options.method, "POST");
    assert.deepEqual(JSON.parse(ui.calls[1].options.body), {action: "suspend"});
    assert.equal(ui.get("selected-status").textContent, "user · suspended");
    assert.equal(ui.get("activate").hidden, false);
    assert.equal(ui.get("suspend").hidden, true);
    assert.equal(ui.get("status").textContent, "Account updated.");
});

test("invalid quota input does not send a mutation", async () => {
    const ui = dashboard([{status: 200, data: accountDetail()}]);
    displayOverview(ui);
    await ui.evaluate('selectAccount("' + accountB.id + '")');
    ui.get("quota-fields").children[0].children[0].value = "101";
    ui.get("quota-form").listeners.submit({preventDefault() {}});
    assert.equal(ui.calls.length, 1);
    assert.match(ui.get("status").textContent, /within the deployment default/);
});

test("audit pagination uses the last verified event and rejects an invalid older page", async () => {
    const event = id => ({id, created_at: 100, action: "suspend",
        actor_id: accountA.id, target_id: accountB.id, detail: {}});
    const first = Array.from({length: 100}, (_, index) => event(200 - index));
    const ui = dashboard([
        {status: 200, data: {events: first}},
        {status: 200, data: {events: [event(101)]}},
        {status: 200, data: {events: [event(100)]}}
    ]);
    await ui.evaluate("loadAudit()");
    assert.equal(ui.get("older").hidden, false);
    assert.equal(ui.get("audit-results").textContent, "100 events loaded");
    await assert.rejects(ui.evaluate("loadAudit(true)"), /Invalid audit report/);
    assert.equal(ui.get("audit").children.length, 100);
    await ui.evaluate("loadAudit(true)");
    assert.equal(ui.calls[1].url, "/api/v1/admin/audit?before=101");
    assert.equal(ui.calls[2].url, "/api/v1/admin/audit?before=101");
    assert.equal(ui.get("audit").children.length, 101);
    assert.equal(ui.get("audit-results").textContent, "101 events loaded");
    assert.equal(ui.get("older").hidden, true);
});
