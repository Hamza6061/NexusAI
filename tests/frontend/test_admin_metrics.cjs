"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");

function dashboard() {
    const elements = new Map();
    const element = () => ({
        textContent: "", children: [], dataset: {}, hidden: false,
        append(...children) { this.children.push(...children); },
        replaceChildren(...children) { this.children = children; },
        addEventListener() {}
    });
    const get = id => {
        if (!elements.has(id)) elements.set(id, element());
        return elements.get(id);
    };
    let invalidate;
    const context = vm.createContext({
        document: {getElementById: get, createElement: element},
        NexusWorkspace: {
            createClient({onInvalid}) {
                invalidate = onInvalid;
                return {initialize: () => new Promise(() => {})};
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
    return {get, report, invalidate, render: value => {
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
