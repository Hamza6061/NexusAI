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

function harness(responses, capability = {status: 200, data: {email_lifecycle_enabled: false, registration_mode: "owner"}}) {
    responses = [capability, ...responses];
    const elements = new Map();
    const calls = [];
    const broadcasts = [];
    let focused = null;
    const windowHandlers = {};
    let reloads = 0;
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
        window: {
            addEventListener(type, handler) { windowHandlers[type] = handler; },
            location: {reload() { reloads++; }},
        },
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
        get reloads() { return reloads; },
        pageEvent(type, persisted = false) { windowHandlers[type]({persisted}); },
        async click(id) {
            let prevented = false;
            await element(id).handlers.click({preventDefault() { prevented = true; }});
            return prevented;
        },
        async submit(id = "account-form") {
            let prevented = false;
            await element(id).handlers.submit({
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
    assert.equal(app.calls.length, 2);
    assert.match(app.element("status").textContent, /do not match/);
    app.element("confirm-password").value = app.element("password").value;
    await app.submit();
    const request = app.calls[2];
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
    assert.equal(app.calls.length, 2);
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
    assert.equal(app.calls.length, 3);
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
    assert.equal(app.calls.length, 2);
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
        assert.equal(app.calls.length, 2);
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


const enabled = {status: 200, data: {email_lifecycle_enabled: true, registration_mode: "owner"}};
const code = "A".repeat(43);
const password = "synthetic password only";

function fillProof(app, value = code, secret = password, confirmation = secret) {
    app.element("email-code").value = value;
    app.element("proof-password").value = secret;
    app.element("proof-confirm").value = confirmation;
}

function assertClearedProof(app) {
    for (const id of ["email-code", "proof-password", "proof-confirm"]) {
        assert.equal(app.element(id).value, "");
    }
    assert.equal(app.element("proof-password").type, "password");
    assert.equal(app.element("proof-confirm").type, "password");
}

test("capability lookup is private, same-origin and fail-closed", async () => {
    const disabled = harness([{status: 401}]);
    await disabled.ready;
    assert.equal(disabled.calls[0].url, "/api/v1/accounts/capabilities");
    assert.equal(disabled.calls[0].options.method, undefined);
    assert.equal(disabled.calls[0].options.cache, "no-store");
    assert.equal(disabled.calls[0].options.mode, "same-origin");
    assert.equal(disabled.calls[0].options.redirect, "error");
    assert.equal(disabled.element("forgot-password").hidden, true);
    await disabled.click("forgot-password");
    await disabled.submit("email-request-form");
    assert.equal(disabled.calls.length, 2);
    for (const capability of [
        {status: 401}, {status: 404}, {status: 503},
        {status: 200, data: null}, {status: 200, data: {}},
        {status: 200, data: {email_lifecycle_enabled: "false"}},
        new Error("unavailable"),
    ]) {
        const app = harness([], capability);
        await app.ready;
        assert.equal(app.element("signed-out").hidden, true);
        assert.equal(app.element("signed-in").hidden, true);
        assert.equal(app.element("status").dataset.error, "true");
        await app.click("choose-register");
        await app.submit();
        await app.submit("email-request-form");
        assert.equal(app.calls.length, 1);
    }
});

test("enabled registration requests only email and redeems proof without logging in", async () => {
    const app = harness([
        {status: 401}, {status: 202},
        {status: 201, data: {id: "a", email: "verified@example.com"}},
    ], enabled);
    await app.ready;
    assert.equal(app.element("forgot-password").hidden, false);
    app.element("password").value = "unsubmitted password";
    await app.click("choose-register");
    assert.equal(app.element("password").value, "");
    assert.equal(app.element("account-form").hidden, true);
    assert.equal(app.element("email-request-form").hidden, false);
    await app.submit();
    assert.equal(app.calls.length, 2);
    app.element("proof-email").value = "pilot@example.com";
    await app.submit("email-request-form");
    assert.equal(app.calls[2].url, "/api/v1/accounts/email/register/request");
    assert.deepEqual(JSON.parse(app.calls[2].options.body), {email: "pilot@example.com"});
    assert.equal(app.element("email-complete-form").hidden, false);
    assert.match(app.element("status").textContent, /If the address is eligible/);
    assert.equal(app.focused, "email-code");
    fillProof(app);
    await app.submit("email-complete-form");
    assert.equal(app.calls[3].url, "/api/v1/accounts/email/register/complete");
    assert.deepEqual(JSON.parse(app.calls[3].options.body), {code, password});
    assert.equal(app.calls[3].options.redirect, "error");
    assert.equal(app.calls[3].options.method, "POST");
    assert.equal(app.element("email").value, "verified@example.com");
    assert.equal(app.element("email-flow").hidden, true);
    assert.equal(app.element("signed-in").hidden, true);
    assert.equal(app.element("account-form").hidden, false);
    assert.match(app.element("status").textContent, /Account created/);
    assert.deepEqual(app.broadcasts, []);
    assertClearedProof(app);
});

test("password recovery uses generic request messaging and resets without creating a session", async () => {
    const app = harness([{status: 401}, {status: 202}, {status: 204}], enabled);
    await app.ready;
    await app.click("forgot-password");
    assert.equal(app.element("page-title").textContent, "Recover access");
    app.element("proof-email").value = "pilot@example.com";
    await app.submit("email-request-form");
    assert.equal(app.calls[2].url, "/api/v1/accounts/email/reset/request");
    assert.deepEqual(JSON.parse(app.calls[2].options.body), {email: "pilot@example.com"});
    assert.match(app.element("status").textContent, /If the address is eligible/);
    fillProof(app);
    await app.submit("email-complete-form");
    assert.equal(app.calls[3].url, "/api/v1/accounts/email/reset/complete");
    assert.deepEqual(JSON.parse(app.calls[3].options.body), {code, password});
    assert.equal(app.element("email").value, "");
    assert.equal(app.element("signed-in").hidden, true);
    assert.equal(app.element("page-title").textContent, "Welcome back");
    assert.match(app.element("status").textContent, /Password reset/);
    assert.equal(app.broadcasts.length, 1);
    assertClearedProof(app);
});

test("email verification failures never fall back to unverified registration", async () => {
    for (const result of [{status: 400}, {status: 404}, {status: 429}, {status: 422}, {status: 200}, {status: 201, data: null}, new Error("connection")]) {
        const app = harness([{status: 401}, {status: 202}, result], enabled);
        await app.ready;
        await app.click("choose-register");
        app.element("proof-email").value = "pilot@example.com";
        await app.submit("email-request-form");
        fillProof(app);
        await app.submit("email-complete-form");
        assert.equal(app.element("signed-in").hidden, true);
        assert.equal(app.element("email-complete-form").hidden, false);
        assert.equal(app.element("status").dataset.error, "true");
        assert.equal(app.calls.length, 4);
        assertClearedProof(app);
        assert.deepEqual(app.broadcasts, []);
        assert.ok(app.calls.every(call => call.url !== "/api/v1/accounts/register"));
    }
});

test("code request errors never advance the form", async () => {
    for (const result of [{status: 200}, {status: 404}, {status: 429}, {status: 422}, new Error("connection")]) {
        const app = harness([{status: 401}, result], enabled);
        await app.ready;
        await app.click("forgot-password");
        app.element("proof-email").value = "pilot@example.com";
        await app.submit("email-request-form");
        assert.equal(app.element("email-request-form").hidden, false);
        assert.equal(app.element("email-complete-form").hidden, true);
        assert.equal(app.element("status").dataset.error, "true");
        await app.submit("email-complete-form");
        assert.equal(app.calls.length, 3);
    }
});

test("invalid code and mismatched passwords are not sent; cancellation wipes secrets", async () => {
    const app = harness([{status: 401}, {status: 202}], enabled);
    await app.ready;
    await app.click("forgot-password");
    app.element("proof-email").value = "pilot@example.com";
    await app.submit("email-request-form");
    fillProof(app, "short");
    await app.click("toggle-proof-password");
    await app.submit("email-complete-form");
    assert.equal(app.calls.length, 3);
    assert.equal(app.element("proof-password").type, "password");
    assert.equal(app.focused, "email-code");
    fillProof(app, code, password, "different password");
    await app.submit("email-complete-form");
    assert.equal(app.calls.length, 3);
    assert.equal(app.focused, "proof-confirm");
    await app.click("cancel-email-flow");
    assertClearedProof(app);
    assert.equal(app.element("proof-email").value, "");
    assert.equal(app.element("email-flow").hidden, true);
    await app.submit("email-complete-form");
    assert.equal(app.calls.length, 3);
});

test("resend uses the previously requested mailbox and clears prior proof", async () => {
    const app = harness([{status: 401}, {status: 202}, {status: 202}], enabled);
    await app.ready;
    await app.click("choose-register");
    app.element("proof-email").value = "original@example.com";
    await app.submit("email-request-form");
    fillProof(app);
    app.element("proof-email").value = "changed@example.com";
    await app.click("resend-code");
    assert.deepEqual(JSON.parse(app.calls[3].options.body), {email: "original@example.com"});
    assertClearedProof(app);
    fillProof(app);
    await app.click("change-proof-email");
    assertClearedProof(app);
    assert.equal(app.element("email-request-form").hidden, false);
    await app.click("resend-code");
    assert.equal(app.calls.length, 4);
});

test("duplicate requests, mode changes and password reveals are blocked during redemption", async () => {
    let finish;
    const pending = new Promise(resolve => { finish = resolve; });
    const app = harness([{status: 401}, {status: 202}, pending], enabled);
    await app.ready;
    await app.click("forgot-password");
    app.element("proof-email").value = "pilot@example.com";
    await app.submit("email-request-form");
    fillProof(app);
    await app.click("toggle-proof-password");
    const attempt = app.submit("email-complete-form");
    await app.click("toggle-proof-password");
    await app.click("cancel-email-flow");
    await app.click("resend-code");
    await app.submit("email-complete-form");
    assert.equal(app.calls.length, 4);
    assert.equal(app.element("proof-password").type, "password");
    assert.equal(app.element("email-complete-form").attributes["aria-busy"], "true");
    finish({status: 400});
    await attempt;
    assertClearedProof(app);
    assert.equal(app.element("email-complete-form").attributes["aria-busy"], "false");
});

test("email proof markup keeps credentials masked and forms initially hidden", () => {
    assert.match(html, /id="email-flow" hidden/);
    for (const form of ["email-request-form", "email-complete-form"]) {
        assert.match(html, new RegExp(`<form id="${form}" method="post" action="/accounts"[^>]* hidden>`));
    }
    assert.match(html, /id="email-code" type="password"[^>]*maxlength="43"/);
    assert.match(html, /id="proof-password" name="password" type="password" autocomplete="new-password"/);
    assert.match(html, /id="forgot-password"[^>]*hidden/);
});


test("restoring account history clears secrets and revalidates the page", async () => {
    const app = harness([{status: 401}, {status: 202}], enabled);
    await app.ready;
    await app.click("forgot-password");
    app.element("proof-email").value = "pilot@example.com";
    await app.submit("email-request-form");
    fillProof(app);
    await app.click("toggle-proof-password");
    app.pageEvent("pagehide");
    assertClearedProof(app);
    app.pageEvent("pageshow", false);
    assert.equal(app.reloads, 0);
    app.pageEvent("pageshow", true);
    assert.equal(app.reloads, 1);
});


test("closed registration keeps sign-in and recovery but blocks creation UI", async () => {
    const app = harness([{status: 401}, {status: 200, data: {id: "a", email: "existing@example.com"}}],
        {status: 200, data: {email_lifecycle_enabled: true, registration_mode: "closed"}});
    await app.ready;
    assert.equal(app.element("mode-switch").hidden, true);
    assert.equal(app.element("registration-closed").hidden, false);
    assert.equal(app.element("forgot-password").hidden, false);
    await app.click("choose-register");
    assert.equal(app.element("email-flow").hidden, true);
    app.element("email").value = "existing@example.com";
    app.element("password").value = password;
    await app.submit();
    assert.equal(app.calls[2].url, "/api/v1/accounts/login");
    assert.equal(app.element("signed-in").hidden, false);
});

test("invitation registration sends the secret only in the request and wipes it", async () => {
    const app = harness([{status: 401}, {status: 202}, {status: 202},
        {status: 201, data: {id: "a", email: "pilot@example.com"}}],
        {status: 200, data: {email_lifecycle_enabled: true, registration_mode: "invitation"}});
    await app.ready;
    await app.click("choose-register");
    assert.equal(app.element("invitation-field").hidden, false);
    assert.equal(app.element("invitation-code").required, true);
    app.element("proof-email").value = "pilot@example.com";
    await app.submit("email-request-form");
    assert.equal(app.calls.length, 2);
    const invite = "I".repeat(43);
    app.element("invitation-code").value = invite;
    await app.submit("email-request-form");
    assert.deepEqual(JSON.parse(app.calls[2].options.body), {email: "pilot@example.com", invitation: invite});
    assert.equal(app.element("invitation-code").value, "");
    assert.equal(app.element("invitation-field").hidden, true);
    await app.click("resend-code");
    assert.equal(app.calls.length, 3);
    assert.equal(app.element("invitation-field").hidden, false);
    assert.equal(app.element("invitation-code").value, "");
    app.element("invitation-code").value = invite;
    await app.submit("email-request-form");
    fillProof(app);
    await app.submit("email-complete-form");
    assert.deepEqual(JSON.parse(app.calls[4].options.body), {code, password});
    assert.equal(app.element("signed-in").hidden, true);
    assert.equal(app.element("invitation-code").value, "");
    assert.equal(app.element("page-title").textContent, "Welcome back");
});

test("unknown or inconsistent registration policy fails closed", async () => {
    for (const data of [
        {email_lifecycle_enabled: true},
        {email_lifecycle_enabled: true, registration_mode: "public"},
        {email_lifecycle_enabled: false, registration_mode: "invitation"},
    ]) {
        const app = harness([], {status: 200, data});
        await app.ready;
        assert.equal(app.element("signed-out").hidden, true);
        assert.equal(app.element("signed-in").hidden, true);
        await app.click("choose-register");
        assert.equal(app.calls.length, 1);
    }
});

test("invitation input is masked, initially hidden and cleared on cancellation", async () => {
    assert.match(html, /id="invitation-field" class="field" hidden/);
    assert.match(html, /id="invitation-code" type="password" autocomplete="off"/);
    const app = harness([{status: 401}], {status: 200, data: {
        email_lifecycle_enabled: true, registration_mode: "invitation"
    }});
    await app.ready;
    await app.click("choose-register");
    app.element("invitation-code").value = "A".repeat(43);
    await app.click("cancel-email-flow");
    assert.equal(app.element("invitation-code").value, "");
    assert.equal(app.element("invitation-field").hidden, true);
    assert.equal(app.calls.length, 2);
});

const onboardingAccount = {id: "a".repeat(32), email: "new@example.com"};

test("new account sees optional introduction and completion is session bound", async () => {
    const app = harness([
        {status: 200, data: onboardingAccount},
        {status: 200, data: {pending: true}},
        {status: 200, data: {pending: false}},
    ]);
    await app.ready;
    assert.equal(app.element("onboarding").hidden, false);
    assert.equal(app.calls[2].url, "/api/v1/accounts/onboarding");
    assert.equal(app.calls[2].options.headers["X-NexusAI-Workspace"], onboardingAccount.id);
    await app.click("finish-onboarding");
    assert.equal(app.calls[3].url, "/api/v1/accounts/onboarding/complete");
    assert.equal(app.calls[3].options.method, "POST");
    assert.equal(app.calls[3].options.headers["X-NexusAI-Workspace"], onboardingAccount.id);
    assert.equal(app.element("onboarding").hidden, true);
    assert.match(app.element("status").textContent, /Introduction completed/);
});

test("existing account or unavailable introduction does not block workspace", async () => {
    for (const result of [{status: 200, data: {pending: false}}, {status: 503},
        {status: 200, data: {pending: "true"}}, new Error("offline")]) {
        const app = harness([{status: 200, data: onboardingAccount}, result]);
        await app.ready;
        assert.equal(app.element("onboarding").hidden, true);
        assert.equal(app.element("signed-in").hidden, false);
        assert.equal(await app.click("open-workspace"), false);
    }
});

test("failed completion keeps introduction and stale identity closes the account view", async () => {
    const app = harness([
        {status: 200, data: onboardingAccount},
        {status: 200, data: {pending: true}},
        {status: 503},
        {status: 409},
    ]);
    await app.ready;
    await app.click("finish-onboarding");
    assert.equal(app.element("onboarding").hidden, false);
    assert.match(app.element("status").textContent, /Could not save/);
    await app.click("finish-onboarding");
    assert.equal(app.element("onboarding").hidden, true);
    assert.equal(app.element("signed-in").hidden, true);
    assert.match(app.element("status").textContent, /session changed/);
});

test("successful sign-out removes first-use guidance", async () => {
    const app = harness([
        {status: 200, data: onboardingAccount},
        {status: 200, data: {pending: true}},
        {status: 204},
    ]);
    await app.ready;
    await app.click("sign-out");
    assert.equal(app.element("onboarding").hidden, true);
    assert.equal(app.element("signed-in").hidden, true);
});
