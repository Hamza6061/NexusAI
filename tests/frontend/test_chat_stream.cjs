const {test} = require("node:test");
const assert = require("node:assert/strict");
const {consume} = require("../../src/nexusai/api/web/chat-stream.js");

const frame = (event, data) => `event: ${event}\r\ndata: ${JSON.stringify(data)}\r\n\r\n`;
function response(text, size = 3) {
    const bytes = new TextEncoder().encode(text);
    return new Response(new ReadableStream({
        start(controller) {
            for (let i = 0; i < bytes.length; i += size) {
                controller.enqueue(bytes.slice(i, i + size));
            }
            controller.close();
        }
    }), {headers: {"content-type": "text/event-stream"}});
}

test("decodes split UTF-8, CRLF, multiple frames, heartbeat and terminal answer", async () => {
    const deltas = [];
    const final = {answer: "Hello 🌍", answered: true, citations: []};
    const result = await consume(response(
        frame("processing", {}) + ": heartbeat\n\n"
        + frame("delta", {text: "Hello "}) + frame("delta", {text: "🌍"})
        + frame("result", final)
    ), delta => deltas.push(delta));
    assert.deepEqual(deltas, ["Hello ", "🌍"]);
    assert.deepEqual(result, final);
});

test("delivers text before the final event arrives", async () => {
    let controller;
    const stream = new ReadableStream({start(value) { controller = value; }});
    const encoder = new TextEncoder();
    const seen = [];
    let first;
    const firstDelta = new Promise(resolve => { first = resolve; });
    const task = consume(new Response(stream, {
        headers: {"content-type": "text/event-stream"}
    }), value => { seen.push(value); first(); });
    controller.enqueue(encoder.encode(frame("delta", {text: "Provisional"})));
    await firstDelta;
    assert.deepEqual(seen, ["Provisional"]);
    controller.enqueue(encoder.encode(frame("result", {answered: true, answer: "Final"})));
    assert.equal((await task).answer, "Final");
});

test("rejects missing final event and an incomplete last frame", async () => {
    await assert.rejects(consume(response(frame("delta", {text: "partial"})), () => {}),
        /before completion/);
    await assert.rejects(consume(response(frame("result", {answer: "final", answered: true}).slice(0, -2)), () => {}),
        /before completion/);
});

test("handles error event after a partial reply", async () => {
    await assert.rejects(consume(response(frame("delta", {text: "partial"})
        + frame("error", {error: {message: "Unavailable"}})), () => {}), /Unavailable/);
});

test("rejects wrong content type, invalid delta and invalid result", async () => {
    await assert.rejects(consume(new Response("not SSE"), () => {}), /Invalid live response/);
    await assert.rejects(consume(response(frame("delta", {text: 42})), () => {}), /Invalid live text/);
    await assert.rejects(consume(response(frame("result", {answer: 42})), () => {}), /Invalid completed response/);
});

test("propagates an aborted body and releases its reader", async () => {
    let controller;
    const body = new ReadableStream({start(value) { controller = value; }});
    const task = consume(new Response(body, {headers: {"content-type": "text/event-stream"}}), () => {});
    controller.error(new DOMException("Aborted", "AbortError"));
    await assert.rejects(task, {name: "AbortError"});
    assert.equal(body.locked, false);
});
