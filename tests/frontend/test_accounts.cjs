"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");

const source = fs.readFileSync(
    path.join(__dirname, "../../src/nexusai/api/web/accounts.js"), "utf8"
);

function harness(responses) {
    const elements = new Map();
    const calls = [];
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
                focus() {},
            });
        }
        return elements.get(id);
    }
    vm.runInNewContext(source, {
        document: {getElementById: element},
        fetch: async (url, options) => {
            calls.push({url, options});
            assert.ok(responses.length, "Unexpected request");
            const result = responses.shift();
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
        async click(id) { await element(id).handlers.click(); },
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
