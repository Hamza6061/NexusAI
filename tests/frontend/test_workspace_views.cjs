"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");
const {randomUUID} = require("node:crypto");

const web = path.join(__dirname, "../../src/nexusai/api/web");
const source = fs.readFileSync(path.join(web, "workspace.js"), "utf8");
const markup = fs.readFileSync(path.join(web, "index.html"), "utf8");
const {createClient} = require(path.join(web, "workspace-session.js"));
const pdf = require(path.join(web, "answer-pdf.js"));
const office = require(path.join(web, "answer-office.js"));
const account = "a".repeat(32);
const docId = "59364f8d-bca0-4caa-bc14-219a8d852c43";
const documents = {documents: [{
    document: {document_id: docId, filename: "<b>Report.pdf</b>", format: "pdf", size_bytes: 2048},
    chunk_count: 12
}]};
const usage = {
    enabled: true,
    daily: {requests: 7, deep_research: 1, cloud_calls: 9, accounted_tokens: 1200},
    monthly: {requests: 45, deep_research: 5, cloud_calls: 60, accounted_tokens: 6000,
        input_tokens: 5000, output_tokens: 1000, web_calls: 4, estimated_microusd: 125000,
        uncertain_calls: 1},
    limits: {requests_per_day: 50, requests_per_month: 500, research_per_day: 3,
        research_per_month: 30, cloud_calls_per_day: 100, cloud_calls_per_month: 500,
        tokens_per_day: 100000, tokens_per_month: 1000000, account_budget_microusd: 8000000}
};

function harness({compact = false, isolated = true, officeAvailable = true} = {}) {
    const nodes = new Map();
    const requests = [];
    const downloads = [];
    const revoked = [];
    const exported = [];
    let pendingContext = null;
    let pdfError = false;
    let chatAnswer = "Synthetic answer";
    let activeElement;
    let responseDocuments = documents;
    let responseUsage = usage;
    let currentId = account;
    let promptValue = "Updated conversation";
    let pendingMutation = null;
    let context = null;
    let mediaListener;
    const events = {};
    class Node {
        constructor(tag = "div") {
            this.tag = tag;
            this.children = [];
            this.hidden = false;
            this.disabled = false;
            this.checked = false;
            this.attributes = new Map();
            this.dataset = {};
            this._value = "";
            this._text = "";
            this._selectedIndex = -1;
            const classes = new Set();
            this.classList = {add: name => classes.add(name), remove: name => classes.delete(name),
                contains: name => classes.has(name)};
        }
        set textContent(value) { this._text = String(value); this.children = []; }
        get textContent() { return this._text + this.children.map(child => child.textContent).join(""); }
        get value() { return this.tag === "select" ? (this.children[this._selectedIndex]?.value || "") : this._value; }
        set value(value) {
            if (this.tag === "select") this._selectedIndex = this.children.findIndex(child => child.value === value);
            else this._value = value;
        }
        get selectedIndex() { return this._selectedIndex; }
        set selectedIndex(value) { this._selectedIndex = value; }
        append(...children) { this.children.push(...children); }
        replaceChildren(...children) {
            this._text = "";
            this.children = children;
            if (this.tag === "select") this.selectedIndex = children.length ? 0 : -1;
        }
        setAttribute(key, value) { this.attributes.set(key, String(value)); }
        removeAttribute(key) { this.attributes.delete(key); }
        getAttribute(key) { return this.attributes.get(key); }
        focus() { activeElement = this; }
        click() {
            if (this.tag === "a" && this.download) downloads.push({href: this.href, name: this.download});
            return this.onclick?.();
        }
        remove() {}
        contains(node) { return this === node || this.children.some(child => child.contains(node)); }
        querySelector(query) {
            const match = query.match(/option\[value="([^"]+)"\]/);
            return match ? this.children.find(child => child.value === match[1]) : null;
        }
    }
    class Option extends Node {
        constructor(text, value) { super("option"); this.textContent = text; this.value = value; }
    }
    for (const match of markup.matchAll(/<([a-z][a-z0-9-]*)\b[^>]*\bid="([^"]+)"[^>]*>/gi)) {
        const node = new Node(match[1]);
        node.hidden = /\shidden(?:[\s>]|$)/.test(match[0]);
        nodes.set(match[2], node);
    }
    const get = id => {
        assert.ok(nodes.has(id), "Unknown DOM ID: " + id);
        return nodes.get(id);
    };
    get("mode").replaceChildren(...Array.from(markup.matchAll(/<option value="([^"]+)"[^>]*>([^<]+)<\/option>/g),
        match => new Option(match[2], match[1])).filter(option => option.value !== ""));
    get("mode").value = "general";
    get("documents").replaceChildren(new Option("All documents", ""));
    const body = new Node("body");
    body.classList.add("initializing");
    const media = {matches: compact, addEventListener(type, listener) { mediaListener = listener; }};
    const localStorage = {
        getItem() { if (isolated) throw new Error("Isolated workspace accessed local storage"); return null; },
        setItem() { throw new Error("Unexpected browser storage write"); },
        removeItem() { if (isolated) throw new Error("Isolated workspace accessed local storage"); }
    };
    const fetcher = async (url, options) => {
        requests.push({url, options});
        const reply = (data, status = 200) => ({
            ok: status >= 200 && status < 300, status, headers: new Headers(),
            json: async () => data
        });
        if (url === "/api/v1/workspace/context") {
            if (pendingContext) await pendingContext;
            return reply({isolated, account_id: isolated ? currentId : null});
        }
        if (isolated) assert.equal(options.headers.get("X-NexusAI-Workspace"), account);
        if (url === "/api/v1/admin/context") return reply({}, 403);
        if (url === "/health") return reply({status: "ok"});
        if (url === "/api/v1/chat/capabilities") return reply({cloud_streaming: false, private_accounts: isolated});
        if (url === "/api/v1/documents") {
            if (options.method === "POST") return reply({}, 201);
            return reply(await responseDocuments);
        }
        if (url.startsWith("/api/v1/documents?") && options.method === "POST") return reply({}, 201);
        if (url === "/api/v1/usage") return reply(await responseUsage);
        if (url === "/api/v1/conversations") {
            if (options.method === "POST") return reply({id: "conversation-id"}, 201);
            if (options.method === "DELETE") return reply({cleared: true});
            return reply([{id: "saved-id", title: "Research notes"}]);
        }
        if (url === "/api/v1/conversations/saved-id" && !options.method) {
            return reply({turns: []});
        }
        if (url.startsWith("/api/v1/conversations/") && options.method === "PATCH") {
            if (pendingMutation) await pendingMutation;
            return reply({id: "saved-id"});
        }
        if (url.startsWith("/api/v1/conversations/") && options.method === "DELETE") return reply({deleted: true});
        if (url === "/api/v1/chat") return chatAnswer === null
            ? reply({message: "Model unavailable"}, 503) : reply({answer: chatAnswer});
        throw new Error("Unexpected API path " + url);
    };
    const doc = {
        body, getElementById: get, createElement: tag => new Node(tag),
        addEventListener: (type, handler) => { events[type] = handler; },
        visibilityState: "visible", get activeElement() { return activeElement; }
    };
    vm.runInNewContext(source, {
        document: doc,
        window: {matchMedia: () => media, addEventListener: () => {}},
        NexusWorkspace: {createClient({onInvalid}) {
            context = createClient({onInvalid, fetcher});
            return context;
        }},
        NexusMarkdown: {render(target, value) { target.textContent = value; }},
        NexusAnswerPDF: {...pdf, create(title, message) {
            if (pdfError) throw new Error("Export size limit");
            exported.push({title, message});
            return new Blob(["%PDF-test"], {type: "application/pdf"});
        }},
        NexusAnswerOffice: officeAvailable ? {...office, create(format, title, message) {
            if (pdfError) throw new Error("Export size limit");
            exported.push({format, title, message});
            return new Blob(["office-test"], {type: "application/octet-stream"});
        }} : undefined,
        crypto: {randomUUID}, localStorage, Option, URLSearchParams,
        URL: class extends URL {
            static createObjectURL() { return "blob:local-" + exported.length; }
            static revokeObjectURL(value) { revoked.push(value); }
        }, Headers,
        setTimeout() {}, setInterval() {}, requestAnimationFrame() { return 1; }, cancelAnimationFrame() {},
        prompt: () => promptValue, confirm: () => true,
        console
    });
    return {
        get, requests, events, body, downloads, exported, revoked,
        deferContext(value) { pendingContext = value; },
        failPdf() { pdfError = true; },
        answer(value) { chatAnswer = value; },
        get activeElement() { return activeElement; },
        ready: new Promise(resolve => setImmediate(resolve)),
        docs(value) { responseDocuments = value; },
        usage(value) { responseUsage = value; },
        invalidate() { context.invalidate(); },
        async switchAccount() {
            currentId = "b".repeat(32);
            await context.verify().catch(() => {});
        },
        setCompact(value) { media.matches = value; mediaListener(); },
        deferMutation(value) { pendingMutation = value; },
        async submit() {
            let prevented = false;
            await get("chat-form").onsubmit({preventDefault() { prevented = true; }});
            assert.ok(prevented);
        }
    };
}

test("workspace controls are unique, local, labelled and hidden views start closed", () => {
    const ids = Array.from(markup.matchAll(/\bid="([^"]+)"/g), match => match[1]);
    assert.equal(new Set(ids).size, ids.length);
    for (const id of ["library-view", "usage-view", "sidebar-backdrop"]) {
        assert.match(markup, new RegExp('id="' + id + '"[^>]*\\bhidden\\b'));
    }
    assert.match(markup, /for="history-filter"/);
    assert.match(markup, /for="document-filter"/);
    assert.match(markup, /for="question"/);
    assert.doesNotMatch(markup, /(?:href|src)="https?:|onclick=|<script>\s*\S/i);
});

test("navigation preserves a draft, conversation history and same-origin session binding", async () => {
    const app = harness();
    await app.ready;
    assert.equal(app.body.classList.contains("initializing"), false);
    app.get("question").value = "Unsaved draft";
    app.get("nav-library").click();
    assert.equal(app.get("messages").hidden, true);
    assert.equal(app.get("composer").hidden, true);
    assert.equal(app.get("library-view").hidden, false);
    assert.equal(app.get("nav-library").getAttribute("aria-current"), "page");
    assert.equal(app.activeElement, app.get("library-heading"));
    app.get("nav-usage").click();
    assert.equal(app.get("library-view").hidden, true);
    assert.equal(app.get("usage-view").hidden, false);
    app.get("nav-chat").click();
    assert.equal(app.get("composer").hidden, false);
    assert.equal(app.get("question").value, "Unsaved draft");
    assert.ok(app.requests.every(request => request.url.startsWith("/")));
});

test("document filter renders text and selected-document action binds scope without submitting", async () => {
    const app = harness();
    await app.ready;
    app.get("nav-library").click();
    assert.match(app.get("document-list").textContent, /<b>Report.pdf<\/b>/);
    app.get("document-filter").value = "missing";
    app.get("document-filter").oninput();
    assert.equal(app.get("document-list").children.length, 0);
    assert.match(app.get("document-empty").textContent, /No documents match/);
    app.get("document-filter").value = "REPORT";
    app.get("document-filter").oninput();
    const row = app.get("document-list").children[0];
    row.children[1].click();
    assert.equal(app.get("mode").value, "documents");
    assert.equal(app.get("documents").value, docId);
    assert.equal(app.get("document-scope").hidden, false);
    assert.equal(app.get("messages").hidden, false);
    assert.ok(!app.requests.some(request => request.url === "/api/v1/chat"));
    app.get("question").value = "Summarise this document.";
    await app.submit();
    const request = app.requests.find(item => item.url === "/api/v1/chat");
    assert.equal(JSON.parse(request.options.body).document_id, docId);
    assert.equal(request.options.headers.get("X-NexusAI-Workspace"), account);
});

test("a missing previously selected document blocks broadened requests until explicit scope choice", async () => {
    const app = harness();
    await app.ready;
    app.get("document-list").children[0].children[1].click();
    app.docs({documents: []});
    await app.get("refresh-library").click();
    assert.equal(app.get("documents").selectedIndex, -1);
    app.get("question").value = "Check scope";
    await app.submit();
    assert.ok(!app.requests.some(request => request.url === "/api/v1/chat"));
    assert.match(app.get("notice").textContent, /Choose a document scope/);
    app.get("documents").value = "";
    app.get("documents").onchange();
    await app.submit();
    const request = app.requests.find(item => item.url === "/api/v1/chat");
    assert.ok(request);
    assert.equal(JSON.parse(request.options.body).document_id, undefined);
});

test("usage shows actual numeric allowances and hides stale report on invalid response", async () => {
    const app = harness();
    await app.ready;
    assert.equal(app.get("usage-panel").hidden, false);
    assert.equal(app.get("usage-cards").children.length, 4);
    assert.equal(app.get("usage-cards").children[0].children[2].value, 7);
    assert.equal(app.get("usage-cards").children[0].children[2].max, 50);
    assert.equal(app.get("usage-values").children.length, 24);
    assert.match(app.get("usage-note").textContent, /Not an OpenAI invoice/);
    app.usage({...usage, monthly: {...usage.monthly, uncertain_calls: -1}});
    await app.get("refresh-usage").click();
    assert.equal(app.get("usage-panel").hidden, true);
    assert.equal(app.get("usage-cards").children.length, 0);
    assert.match(app.get("usage-status").textContent, /unavailable/);
    app.usage({enabled: false});
    await app.get("refresh-usage").click();
    assert.match(app.get("usage-status").textContent, /disabled/);
});

test("local mode does not request an account usage report", async () => {
    const app = harness({isolated: false});
    await app.ready;
    app.get("nav-usage").click();
    assert.equal(app.get("usage-panel").hidden, true);
    assert.match(app.get("usage-status").textContent, /isolated account/);
    assert.ok(!app.requests.some(request => request.url === "/api/v1/usage"));
});

test("compact navigation works with focus, escape and view changes", async () => {
    const app = harness({compact: true});
    await app.ready;
    assert.equal(app.get("sidebar").hidden, true);
    app.get("toggle-sidebar").click();
    assert.equal(app.get("sidebar").hidden, false);
    assert.equal(app.get("workspace-main").inert, true);
    assert.equal(app.activeElement, app.get("close-sidebar"));
    app.events.keydown({key: "Escape", preventDefault() {}});
    assert.equal(app.get("sidebar").hidden, true);
    assert.equal(app.get("workspace-main").inert, false);
    assert.equal(app.activeElement, app.get("toggle-sidebar"));
    app.get("toggle-sidebar").click();
    app.get("nav-library").click();
    assert.equal(app.get("sidebar").hidden, true);
    assert.equal(app.get("sidebar-backdrop").hidden, true);
    assert.equal(app.activeElement, app.get("library-heading"));
    app.setCompact(false);
    assert.equal(app.get("sidebar").hidden, false);
    assert.equal(app.get("workspace-main").inert, false);
});

test("searching conversations is local; rename is locked while mutation is in flight", async () => {
    const app = harness();
    await app.ready;
    app.get("history-filter").value = "research";
    app.get("history-filter").oninput();
    assert.equal(app.get("history").children.length, 1);
    assert.match(app.get("history").textContent, /Research notes/);
    app.get("history").children[0].click();
    let release;
    app.deferMutation(new Promise(resolve => { release = resolve; }));
    const pending = app.get("rename-chat").click();
    assert.equal(app.get("send").disabled, true);
    assert.equal(app.get("new-chat").disabled, true);
    await app.submit();
    assert.ok(!app.requests.some(request => request.url === "/api/v1/chat"));
    release();
    await pending;
    assert.equal(app.get("send").disabled, false);
    app.get("history-filter").value = "";
    app.get("history-filter").oninput();
    assert.match(app.get("history").textContent, /Updated conversation/);
    assert.match(app.get("conversation-status").textContent, /renamed/);
});

test("session invalidation clears views and suppresses late document and usage responses", async () => {
    const app = harness();
    await app.ready;
    let releaseDocs, releaseUsage;
    app.docs(new Promise(resolve => { releaseDocs = resolve; }));
    app.usage(new Promise(resolve => { releaseUsage = resolve; }));
    const library = app.get("refresh-library").click();
    const report = app.get("refresh-usage").click();
    await app.switchAccount();
    releaseDocs(documents);
    releaseUsage(usage);
    await Promise.all([library, report]);
    assert.equal(app.body.classList.contains("initializing"), true);
    assert.equal(app.get("document-list").children.length, 0);
    assert.equal(app.get("usage-cards").children.length, 0);
    assert.equal(app.get("history").children.length, 0);
    assert.equal(app.get("documents").children.length, 0);
    assert.equal(app.get("sidebar").hidden, true);
});

test("uploads use the existing session-bound document API and refresh the catalogue", async () => {
    const app = harness();
    await app.ready;
    app.get("nav-library").click();
    const input = app.get("files");
    input.files = [{name: "synthetic report.txt", size: 9}];
    input.value = "selected";
    await input.onchange({target: input});
    const upload = app.requests.find(request => request.url.startsWith("/api/v1/documents?"));
    assert.ok(upload);
    assert.equal(new URL(upload.url, "https://local.example").searchParams.get("filename"), "synthetic report.txt");
    assert.equal(upload.options.method, "POST");
    assert.equal(upload.options.headers.get("Content-Type"), "application/octet-stream");
    assert.equal(upload.options.headers.get("X-NexusAI-Workspace"), account);
    assert.equal(input.value, "");
    assert.equal(app.get("upload-documents").disabled, false);
    assert.match(app.get("upload-status").textContent, /1 indexed · 0 failed/);
    assert.ok(app.requests.filter(request => request.url === "/api/v1/documents").length >= 2);
});

test("older catalogue response cannot overwrite a newer result", async () => {
    const app = harness();
    await app.ready;
    let release;
    app.docs(new Promise(resolve => { release = resolve; }));
    const earlier = app.get("refresh-library").click();
    app.docs({documents: []});
    await app.get("refresh-library").click();
    release(documents);
    await earlier;
    assert.equal(app.get("document-list").children.length, 0);
    assert.equal(app.get("library-status").textContent, "0 indexed documents");
});

test("deleting saved conversation leaves other navigation and documents intact", async () => {
    const app = harness();
    await app.ready;
    app.get("history-filter").value = "Research";
    app.get("history-filter").oninput();
    app.get("history").children[0].click();
    app.get("nav-library").click();
    await app.get("delete-chat").click();
    assert.ok(app.requests.some(request => request.url === "/api/v1/conversations/saved-id"
        && request.options.method === "DELETE"));
    assert.doesNotMatch(app.get("history").textContent, /Research notes/);
    assert.equal(app.get("library-view").hidden, false);
    assert.equal(app.get("document-list").children.length, 1);
    assert.match(app.get("conversation-status").textContent, /deleted/);
});

function pdfButtons(app) {
    return app.get("messages").children.flatMap(article =>
        article.children.flatMap(child =>
            child.children.filter(button => button.textContent === "Download PDF")));
}

test("completed answers offer a PDF button and export never invokes inference", async () => {
    const app = harness();
    await app.ready;
    app.get("question").value = "Explain machine learning.";
    await app.submit();
    const before = app.requests.length;
    assert.equal(pdfButtons(app).length, 1);
    await pdfButtons(app)[0].click();
    assert.equal(app.exported.length, 1);
    assert.equal(app.exported[0].message.text, "Synthetic answer");
    assert.equal(app.downloads.length, 1);
    assert.match(app.downloads[0].name, /^Nexumetria-.*\.pdf$/);
    assert.deepEqual(app.requests.slice(before).map(x => x.url), ["/api/v1/workspace/context"]);
    assert.match(app.get("export-status").textContent, /PDF prepared/);
    app.invalidate();
    assert.equal(app.get("export-status").textContent, "");
    assert.deepEqual(app.revoked, ["blob:local-1"]);
});

test("PDF follow-up performs a local export, not a chat or quota-consuming request", async () => {
    const app = harness();
    await app.ready;
    app.get("question").value = "Explain machine learning.";
    await app.submit();
    const before = app.requests.length;
    app.get("question").value = "Convert to PDF";
    await app.submit();
    assert.equal(app.downloads.length, 1);
    assert.equal(app.get("question").value, "");
    assert.deepEqual(app.requests.slice(before).map(x => x.url), ["/api/v1/workspace/context"]);
    assert.equal(app.get("messages").children.length, 2);
    app.get("question").value = "How can I convert an image to PDF?";
    await app.submit();
    assert.equal(app.requests.filter(x => x.url === "/api/v1/chat").length, 2);
});

test("export command without a completed answer does not send a model request", async () => {
    const app = harness();
    await app.ready;
    app.get("question").value = "Convert to PDF";
    await app.submit();
    assert.match(app.get("export-status").textContent, /no completed answer/);
    assert.equal(app.downloads.length, 0);
    assert.equal(app.requests.filter(x => x.url === "/api/v1/chat").length, 0);
    app.answer(null);
    app.get("question").value = "Failed question";
    await app.submit();
    assert.equal(pdfButtons(app).length, 0);
    app.get("question").value = "Convert to PDF";
    await app.submit();
    assert.equal(app.downloads.length, 0);
    assert.equal(app.requests.filter(x => x.url === "/api/v1/chat").length, 1);
});

test("session invalidation and view changes suppress pending PDF downloads", async () => {
    for (const change of ["identity", "view"]) {
        const app = harness();
        await app.ready;
        app.get("question").value = "Explain machine learning.";
        await app.submit();
        let release;
        app.deferContext(new Promise(resolve => { release = resolve; }));
        const exporting = pdfButtons(app)[0].click();
        if (change === "identity") app.invalidate();
        else {
            app.get("nav-library").click();
            app.get("nav-chat").click();
        }
        release();
        await exporting;
        assert.equal(app.downloads.length, 0);
        assert.equal(app.exported.length, 0);
        assert.equal(app.get("export-status").textContent, "");
    }
});

test("failed local PDF generation reports failure without a download or model fallback", async () => {
    const app = harness();
    await app.ready;
    app.get("question").value = "Explain machine learning.";
    await app.submit();
    app.failPdf();
    app.get("question").value = "Convert to PDF";
    await app.submit();
    assert.equal(app.downloads.length, 0);
    assert.match(app.get("export-status").textContent, /PDF export unavailable/);
    assert.equal(app.requests.filter(x => x.url === "/api/v1/chat").length, 1);
    assert.equal(app.get("question").value, "Convert to PDF");
});

function officeControls(app) {
    return app.get("messages").children.flatMap(article => article.children.flatMap(actions =>
        actions.children.filter(group => group.children.some(child => child.tag === "select" &&
            child.getAttribute("aria-label") === "Answer export format"))));
}

test("completed replies expose accessible format selection and download only the chosen answer", async () => {
    const app = harness();
    await app.ready;
    app.get("question").value = "First question";
    app.answer("First answer");
    await app.submit();
    app.get("question").value = "Second question";
    app.answer("Second answer");
    await app.submit();
    const groups = officeControls(app);
    assert.equal(groups.length, 2);
    const [select, button] = groups[0].children;
    assert.equal(button.disabled, true);
    assert.deepEqual(select.children.map(o => o.value), ["","docx","xlsx","pptx","rtf","csv","txt","eml"]);
    select.value = "xlsx";
    select.onchange();
    assert.equal(button.disabled, false);
    const before = app.requests.length;
    await button.click();
    assert.equal(app.exported[0].format, "xlsx");
    assert.equal(app.exported[0].message.text, "First answer");
    assert.match(app.downloads[0].name, /\.xlsx$/);
    assert.equal(button.disabled, false);
    assert.deepEqual(app.requests.slice(before).map(x=>x.url),["/api/v1/workspace/context"]);
});

test("explicit Office and interchange commands bypass inference and preserve conversation", async () => {
    const app = harness();
    await app.ready;
    app.get("question").value = "Explain machine learning";
    await app.submit();
    for (const [command, format] of [
        ["Convert to Microsoft Word document", "docx"],
        ["Export this into Excel", "xlsx"],
        ["Make it a PowerPoint presentation.", "pptx"],
        ["Save as RTF", "rtf"],
        ["Download CSV", "csv"],
        ["Convert to plain text", "txt"],
        ["Export to Outlook email", "eml"],
        ["Convert to .doc", "docx"],
        ["Please download as .xlsx file please!", "xlsx"]
    ]) {
        const before = app.requests.length;
        app.get("question").value = command;
        await app.submit();
        assert.equal(app.exported.at(-1).format, format, command);
        assert.ok(app.downloads.at(-1).name.endsWith("."+format), command);
        assert.equal(app.get("question").value, "");
        assert.deepEqual(app.requests.slice(before).map(x=>x.url),["/api/v1/workspace/context"]);
    }
    assert.equal(app.get("messages").children.length, 2);
    assert.equal(app.requests.filter(x=>x.url==="/api/v1/chat").length,1);
    app.get("question").value = "How can I convert a PDF to Microsoft Word?";
    await app.submit();
    assert.equal(app.requests.filter(x=>x.url==="/api/v1/chat").length,2);
});

test("failed or unavailable Office writer leaves the command draft and never calls the model", async () => {
    for (const available of [true,false]) {
        const app = harness({officeAvailable:available});
        await app.ready;
        app.get("question").value = "Explain machine learning";
        await app.submit();
        app.failPdf();
        app.get("question").value = "Convert to Word";
        await app.submit();
        assert.equal(app.downloads.length,0);
        assert.equal(app.get("question").value,"Convert to Word");
        assert.match(app.get("export-status").textContent,/Word \(\.docx\) export unavailable/);
        assert.equal(app.requests.filter(x=>x.url==="/api/v1/chat").length,1);
    }
});

test("Office export commands fail closed without a complete answer or on account change", async () => {
    const app = harness();
    await app.ready;
    app.get("question").value = "Convert to Excel";
    await app.submit();
    assert.equal(app.requests.filter(x=>x.url==="/api/v1/chat").length,0);
    assert.equal(officeControls(app).length,0);
    app.answer(null);
    app.get("question").value = "Failed question";
    await app.submit();
    assert.equal(officeControls(app).length,0);
    app.get("question").value = "Convert to PowerPoint";
    await app.submit();
    assert.equal(app.downloads.length,0);
    app.answer("Verified response");
    app.get("question").value = "Another question";
    await app.submit();
    let release;
    app.deferContext(new Promise(resolve => {release = resolve;}));
    app.get("question").value = "Convert to Word";
    const pending = app.submit();
    app.invalidate();
    release();
    await pending;
    assert.equal(app.downloads.length,0);
    assert.equal(app.exported.length,0);
    assert.equal(app.get("export-status").textContent,"");
});
