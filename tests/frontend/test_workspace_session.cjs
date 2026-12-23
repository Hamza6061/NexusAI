const {test} = require("node:test");
const assert = require("node:assert/strict");
const {createClient} = require("../../src/nexusai/api/web/workspace-session.js");

const A = "a".repeat(32);
const B = "b".repeat(32);
const json = (value, status = 200) => new Response(JSON.stringify(value), {status});

test("bootstrap and bind every API call to the verified session", async () => {
    const seen = [];
    const client = createClient({fetcher: async (path, options) => {
        seen.push([path, options]);
        return path.endsWith("/context") ? json({isolated: true, account_id: A}) : json({});
    }});
    await assert.rejects(client.request("/api/v1/documents"), /closed/);
    assert.equal(await client.initialize(), true);
    await client.request("/api/v1/chat", {
        method: "POST", headers: {"X-NexusAI-Workspace": B, "Content-Type": "application/json"}
    });
    assert.equal(seen[1][1].headers.get("X-NexusAI-Workspace"), A);
    assert.equal(seen[1][1].headers.get("Content-Type"), "application/json");
    assert.equal(seen[1][1].credentials, "same-origin");
    assert.equal(seen[1][1].redirect, "error");
    await assert.rejects(client.request("//example.org"), /relative/);
    await assert.rejects(client.request("/\\example.org"), /relative/);
});

test("identity change invalidates instead of rebinding a stale tab", async () => {
    let account = A;
    let invalidations = 0;
    const client = createClient({
        fetcher: async () => json({isolated: true, account_id: account}),
        onInvalid: () => invalidations++
    });
    await client.initialize();
    account = B;
    await assert.rejects(client.verify(), /changed/);
    assert.equal(client.closed, true);
    assert.equal(invalidations, 1);
    await assert.rejects(client.request("/api/v1/documents"), /closed/);
    await assert.rejects(client.initialize(), /closed/);
});

test("server rejection closes workspace and never returns foreign data", async () => {
    const client = createClient({fetcher: async path => path.endsWith("/context")
        ? json({isolated: true, account_id: A})
        : new Response("forbidden", {status: 409, headers: {"X-NexusAI-Workspace-Invalid": "1"}})});
    await client.initialize();
    await assert.rejects(client.request("/api/v1/documents"), /changed/);
    assert.equal(client.closed, true);
});

test("missing or malformed bootstrap fails closed, not into legacy state", async () => {
    for (const value of [null, {}, {isolated: false, account_id: A}, {isolated: true, account_id: ".."}]) {
        const client = createClient({fetcher: async () => json(value)});
        await assert.rejects(client.initialize(), /Invalid workspace/);
        assert.equal(client.closed, true);
    }
    const unavailable = createClient({fetcher: async () => json({}, 503)});
    await assert.rejects(unavailable.initialize(), /authentication failed/);
    assert.equal(unavailable.closed, true);
});

test("explicit legacy context preserves owner-only and development access", async () => {
    const client = createClient({fetcher: async (path, options) => {
        if (path.endsWith("/context")) return json({isolated: false, account_id: null});
        assert.equal(options.headers.has("X-NexusAI-Workspace"), false);
        return json({});
    }});
    assert.equal(await client.initialize(), false);
    assert.equal((await client.request("/health", {headers: {"X-NexusAI-Workspace": A}})).ok, true);
});
