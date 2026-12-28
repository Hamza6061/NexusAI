"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");

const web = path.join(__dirname, "../../src/nexusai/api/web");
const read = (name) => fs.readFileSync(path.join(web, name), "utf8");

test("all browser pages use the Nexumetria product identity", () => {
    for (const file of ["index.html", "accounts.html", "admin.html", "landing.html"]) {
        const html = read(file);
        assert.match(html, /<title>Nexumetria — /);
        assert.match(html, /class="brand"[\s\S]*?<[^>]+>Nexumetria<\//);
        assert.doesNotMatch(html, /NexusAI|Nexus<span/);
    }
});

test("workspace labels change without breaking stored conversations or session headers", () => {
    const html = read("index.html");
    const script = read("workspace.js");
    assert.match(html, /Nexumetria Assistant/);
    assert.match(html, /Ask Nexumetria anything/);
    assert.equal((script.match(/element\("strong", "Nexumetria"\)/g) || []).length, 2);
    assert.match(script, /Nexumetria is processing your request/);
    for (const key of [
        "nexusai-studio-chats-v1",
        "nexusai-studio-memory-owner-v1",
        "nexusai-studio-research-owner-v1",
        "nexusai-workspace-session",
        "X-NexusAI-Memory",
        "X-NexusAI-Research",
    ]) {
        assert.ok(script.includes(key), `Missing compatible identifier: ${key}`);
    }
    assert.match(read("workspace-session.js"), /X-NexusAI-Workspace/);
    assert.doesNotMatch(script, /"NexusAI"|NexusAI is processing/);
});

test("landing page is static and navigates to the existing private workspace", () => {
    const html = read("landing.html");
    assert.match(html, /href="\/landing\.css"/);
    assert.match(html, /href="\/"[^>]*>Open workspace/);
    assert.match(html, /Public registrations are not open/);
    assert.doesNotMatch(html, /<script\b|<form\b|src="https?:|href="https?:/i);
    assert.match(read("index.html"), /href="\/welcome"/);
    assert.match(read("accounts.html"), /href="\/welcome" class="brand"/);
});
