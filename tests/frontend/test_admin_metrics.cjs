"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");

function dashboard(responses = []) {
    const elements = new Map();
    const element = () => ({
        textContent: "", value: "", children: [], dataset: {}, hidden: false,
        append(...children) { this.children.push(...children); },
        replaceChildren(...children) { this.children = children; },
        addEventListener() {}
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
        document: {getElementById: get, createElement: element, visibilityState: "visible"},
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
    await ui.evaluate("issueInvitation()");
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
    await ui.evaluate("issueInvitation()");
    ui.invalidate();
    assert.equal(ui.get("issued-code").value, "");
    assert.equal(ui.get("invitation-data").hidden, true);
    assert.equal(ui.get("invitations").children.length, 0);
});

test("a late issue response cannot reveal a code after session loss", async () => {
    let resolve;
    const ui = dashboard([new Promise(done => { resolve = done; })]);
    const action = ui.evaluate("issueInvitation()");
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
    await ui.evaluate("issueInvitation()");
    assert.equal(ui.get("issued-code").value, "");
    assert.equal(ui.get("invitation-secret").hidden, true);
    assert.match(ui.get("invitation-status").textContent, /could not be confirmed/);
});

test("clearing while issuance is in flight suppresses the late receipt", async () => {
    let resolve;
    const ui = dashboard([new Promise(done => { resolve = done; }), {status: 200, data: listing}]);
    const action = ui.evaluate("issueInvitation()");
    ui.evaluate("clearInvitationCode()");
    resolve({status: 201, data: {invitation, code}});
    await action;
    assert.equal(ui.get("issued-code").value, "");
    assert.equal(ui.get("invitation-secret").hidden, true);
    assert.match(ui.get("invitation-status").textContent, /code unavailable/);
});
