"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");

const html = fs.readFileSync(
    path.join(__dirname, "../../src/nexusai/api/web/accounts.html"), "utf8"
);
const source = fs.readFileSync(
    path.join(__dirname, "../../src/nexusai/api/web/accounts.js"), "utf8"
);

function harness(responses) {
    const elements = new Map();
    const calls = [];
    const broadcasts = [];
    let focused = null;
    function element(id) {
        if (!elements.has(id)) {
            elements.set(id, {
                value: "",
                hidden: true,
                dataset: {},
                handlers: {},
                attributes: {},
                setAttribute(key, value) { this.attributes[key] = value; },
                addEventListener(type, handler) { this.handlers[type] = handler; },
                focus() { focused = id; },
            });
        }
        return elements.get(id);
    }
    vm.runInNewContext(source, {
        document: {getElementById: element},
        BroadcastChannel: class {
            constructor(name) { this.name = name; }
            postMessage(message) { broadcasts.push({channel: this.name, message}); }
            close() {}
        },
        fetch: async (url, options) => {
            calls.push({url, options});
            assert.ok(responses.length, "Unexpected request");
            const result = await responses.shift();
            if (result instanceof Error) throw result;
            return {
                ok: result.status >= 200 && result.status < 300,
                status: result.status,
                json: async () => result.data,
            };
        },
    });
    return {
        element,
        calls,
        broadcasts,
        get focused() { return focused; },
        async click(id) {
            let prevented = false;
            await element(id).handlers.click({preventDefault() { prevented = true; }});
            return prevented;
        },
        async submit() {
            let prevented = false;
            await element("account-form").handlers.submit({
                preventDefault() { prevented = true; },
            });
            assert.ok(prevented);
        },
        ready: new Promise(resolve => setImmediate(resolve)),
    };
}

test("registration checks confirmation, sends credentials only to the same-origin POST, then clears them", async () => {
    const app = harness([{status: 401}, {status: 201, data: {id: "123", email: "test@example.com"}}]);
    await app.ready;
    assert.equal(app.element("signed-out").hidden, false);
    await app.click("choose-register");
    app.element("email").value = "test@example.com";
    app.element("password").value = "long synthetic password";
    app.element("confirm-password").value = "different long password";
    await app.submit();
    assert.equal(app.calls.length, 1);
    assert.match(app.element("status").textContent, /do not match/);
    app.element("confirm-password").value = app.element("password").value;
    await app.submit();
    const request = app.calls[1];
    assert.equal(request.url, "/api/v1/accounts/register");
    assert.equal(request.options.method, "POST");
    assert.equal(request.options.credentials, "same-origin");
    assert.equal(JSON.parse(request.options.body).email, "test@example.com");
    assert.equal(app.element("password").value, "");
    assert.equal(app.element("confirm-password").value, "");
    assert.equal(app.element("signed-in").hidden, true);
    assert.match(app.element("status").textContent, /Account created/);
});

test("successful login renders account text; failed logout does not claim success", async () => {
    const app = harness([
        {status: 401},
        {status: 200, data: {id: "a", email: "<unsafe>"}},
        {status: 503},
        {status: 204},
    ]);
    await app.ready;
    app.element("email").value = "test@example.com";
    app.element("password").value = "synthetic password long";
    await app.submit();
    assert.equal(app.element("signed-in").hidden, false);
    assert.equal(app.element("account-email").textContent, "<unsafe>");
    assert.equal(app.element("password").value, "");
    await app.click("sign-out");
    assert.equal(app.element("signed-in").hidden, false);
    assert.match(app.element("status").textContent, /could not be confirmed/);
    await app.click("sign-out");
    assert.equal(app.element("signed-in").hidden, true);
    assert.match(app.element("status").textContent, /Owner access remains active/);
});

test("failed sign-in clears the password and leaves the sign-in form visible", async () => {
    const app = harness([{status: 401}, {status: 401}]);
    await app.ready;
    app.element("password").value = "synthetic wrong password";
    await app.submit();
    assert.equal(app.element("password").value, "");
    assert.equal(app.element("signed-out").hidden, false);
    assert.match(app.element("status").textContent, /Sign-in failed/);
});


test("account markup retains safe routes, labelled credentials and initially hidden forms", () => {
    assert.match(html, /<section id="signed-out" hidden>/);
    assert.match(html, /<section id="signed-in" hidden>/);
    assert.match(html, /<form id="account-form" method="post" action="\/accounts"/);
    for (const id of ["email", "password", "confirm-password"]) {
        assert.ok(html.includes(`for="${id}"`));
        assert.ok(html.includes(`id="${id}"`));
    }
    assert.match(html, /id="password" name="password" type="password"/);
    assert.match(html, /id="confirm-password" type="password"/);
    assert.match(html, /id="toggle-password"[^>]*type="button"/);
    assert.match(html, /href="\/" id="open-workspace"/);
    assert.match(html, /Public registration is disabled/);
    assert.doesNotMatch(html, /(?:src|href)="https?:|onclick=|<script>\s*\S/i);
});

test("mode changes set accessible headings, autocomplete and clear revealed credentials", async () => {
    const app = harness([{status: 401}]);
    await app.ready;
    assert.equal(app.element("page-title").textContent, "Welcome back");
    await app.click("choose-register");
    assert.equal(app.element("page-title").textContent, "Create your account");
    assert.equal(app.element("password").autocomplete, "new-password");
    assert.equal(app.element("confirm-password").required, true);
    assert.equal(app.element("confirmation-field").hidden, false);
    assert.equal(app.element("choose-register").attributes["aria-pressed"], "true");
    app.element("password").value = "a test password only";
    app.element("confirm-password").value = "a test password only";
    await app.click("toggle-password");
    assert.equal(app.element("password").type, "text");
    assert.equal(app.element("confirm-password").type, "text");
    assert.equal(app.element("toggle-password").textContent, "Hide passwords");
    await app.click("choose-login");
    assert.equal(app.element("password").type, "password");
    assert.equal(app.element("confirm-password").type, "password");
    assert.equal(app.element("password").value, "");
    assert.equal(app.element("confirm-password").value, "");
    assert.equal(app.element("confirmation-field").hidden, true);
    assert.equal(app.element("confirm-password").required, false);
    assert.equal(app.element("password").autocomplete, "current-password");
    assert.equal(app.element("toggle-password").textContent, "Show password");
    assert.equal(app.calls.length, 1);
});

test("passwords are masked during submission, duplicate requests and visibility changes are blocked", async () => {
    let finish;
    const pending = new Promise(resolve => { finish = resolve; });
    const app = harness([{status: 401}, pending]);
    await app.ready;
    app.element("password").value = "a test password only";
    await app.click("toggle-password");
    assert.equal(app.element("password").type, "text");
    const attempt = app.submit();
    assert.equal(app.element("password").type, "password");
    assert.equal(app.element("toggle-password").disabled, true);
    assert.equal(app.element("account-form").attributes["aria-busy"], "true");
    await app.click("toggle-password");
    await app.click("choose-register");
    await app.submit();
    assert.equal(app.calls.length, 2);
    assert.equal(app.element("password").type, "password");
    finish({status: 401});
    await attempt;
    assert.equal(app.element("password").value, "");
    assert.equal(app.element("toggle-password").disabled, false);
    assert.equal(app.element("account-form").attributes["aria-busy"], "false");
    assert.equal(app.focused, "password");
});

test("confirmation mismatch remasks both passwords and focuses the confirmation field", async () => {
    const app = harness([{status: 401}]);
    await app.ready;
    await app.click("choose-register");
    app.element("password").value = "synthetic password one";
    app.element("confirm-password").value = "synthetic password two";
    await app.click("toggle-password");
    await app.submit();
    assert.equal(app.calls.length, 1);
    assert.equal(app.element("password").type, "password");
    assert.equal(app.element("confirm-password").type, "password");
    assert.equal(app.focused, "confirm-password");
    assert.equal(app.element("status").dataset.error, "true");
});

test("unavailable or malformed account bootstrap leaves both account views hidden", async () => {
    for (const result of [{status: 503}, {status: 200, data: null}, {status: 200, data: {email: "test@example.com"}}, new Error("network")]) {
        const app = harness([result]);
        await app.ready;
        assert.equal(app.element("signed-out").hidden, true);
        assert.equal(app.element("signed-in").hidden, true);
        assert.equal(app.element("status").dataset.error, "true");
        await app.submit();
        assert.equal(app.calls.length, 1);
        assert.deepEqual(app.broadcasts, []);
    }
});

test("verified sign-in changes account state and logout blocks navigation until confirmed", async () => {
    let finish;
    const pending = new Promise(resolve => { finish = resolve; });
    const app = harness([
        {status: 401},
        {status: 200, data: {id: "a", email: "pilot@example.com"}},
        pending,
        {status: 204},
    ]);
    await app.ready;
    app.element("password").value = "synthetic password";
    await app.submit();
    assert.equal(app.element("page-title").textContent, "Your account");
    assert.equal(app.focused, "page-title");
    assert.equal(await app.click("open-workspace"), false);
    assert.deepEqual(app.broadcasts, [{channel: "nexusai-workspace-session", message: "changed"}]);
    const logout = app.click("sign-out");
    assert.equal(await app.click("open-workspace"), true);
    finish({status: 200});
    await logout;
    assert.equal(app.element("signed-in").hidden, false);
    assert.equal(app.broadcasts.length, 1);
    await app.click("sign-out");
    assert.equal(app.element("page-title").textContent, "Welcome back");
    assert.equal(app.element("signed-out").hidden, false);
    assert.equal(app.broadcasts.length, 2);
    assert.equal(app.focused, "email");
});

test("unexpected successful login response never opens the signed-in state", async () => {
    for (const result of [{status: 201}, {status: 200, data: null}, {status: 200, data: {id: "a"}}]) {
        const app = harness([{status: 401}, result]);
        await app.ready;
        app.element("password").value = "synthetic password";
        await app.submit();
        assert.equal(app.element("signed-in").hidden, true);
        assert.equal(app.element("signed-out").hidden, false);
        assert.equal(app.element("status").dataset.error, "true");
        assert.equal(app.element("password").value, "");
        assert.deepEqual(app.broadcasts, []);
    }
});
