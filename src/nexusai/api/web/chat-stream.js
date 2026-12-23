"use strict";

/* Parse a bounded SSE response without buffering the entire HTTP body. */
const NexusStream = (() => {
    async function consume(response, onDelta) {
        if (!response.ok) throw new Error("Request failed: " + response.status);
        if (!response.body || !response.headers.get("content-type")?.startsWith("text/event-stream")) {
            throw new Error("Invalid live response.");
        }

        const reader = response.body.getReader();
        const decoder = new TextDecoder("utf-8", {fatal: true});
        let buffer = "";
        let event = "";
        let data = [];
        let eventSize = 0;
        let total = 0;
        let result = null;

        function readLine(line) {
            if (line.endsWith("\r")) line = line.slice(0, -1);
            if (line.startsWith("event:")) {
                event = line.slice(6).trim();
            } else if (line.startsWith("data:")) {
                const value = line.slice(5).replace(/^ /, "");
                eventSize += value.length;
                if (eventSize > 1_000_000 || data.length >= 1024) {
                    throw new Error("Live event exceeds limit.");
                }
                data.push(value);
            } else if (!line && data.length) {
                const payload = JSON.parse(data.join("\n"));
                if (event === "delta") {
                    if (typeof payload?.text !== "string") throw new Error("Invalid live text.");
                    total += payload.text.length;
                    if (total > 200_000) throw new Error("Live answer exceeds limit.");
                    onDelta(payload.text);
                } else if (event === "error") {
                    throw new Error(payload?.error?.message || "Live response interrupted.");
                } else if (event === "result") {
                    if (typeof payload?.answer !== "string" || typeof payload.answered !== "boolean") {
                        throw new Error("Invalid completed response.");
                    }
                    result = payload;
                }
                event = "";
                data = [];
                eventSize = 0;
            } else if (!line) {
                event = "";
            }
        }

        try {
            while (true) {
                const {value, done} = await reader.read();
                buffer += decoder.decode(value, {stream: !done});
                let newline;
                while ((newline = buffer.indexOf("\n")) !== -1) {
                    readLine(buffer.slice(0, newline));
                    buffer = buffer.slice(newline + 1);
                    if (result) return result;
                }
                if (buffer.length > 1_000_000) throw new Error("Live response exceeds limit.");
                if (done) throw new Error("Live response ended before completion.");
            }
        } finally {
            try { await reader.cancel(); } catch { /* already closed or aborted */ }
            reader.releaseLock();
        }
    }

    return {consume};
})();

if (typeof module !== "undefined" && module.exports) module.exports = NexusStream;
