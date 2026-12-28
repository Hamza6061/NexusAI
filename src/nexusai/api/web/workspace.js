"use strict";

const $ = id => document.getElementById(id);
const key = "nexusai-studio-chats-v1";
const memoryKey = "nexusai-studio-memory-owner-v1";
const researchKey = "nexusai-studio-research-owner-v1";
let chats = [];
let active = null;
let busy = false;
let exportingAnswer = false;
let exportRevision = 0;
const exportURLs = new Set();
let cloudStreaming = false;
let agentMemoryAvailable = false;
let liveController = null;
let liveText = "";
let liveFrame = null;
let pendingImage = null;
let pendingImageURL = null;
let usageEnabled = null;
let usageRevision = 0;
let libraryRevision = 0;
let libraryRecords = [];
let libraryReady = false;
let libraryUploading = false;
let scopeNeedsReview = false;
let activeView = "chat";
const compactLayout = window.matchMedia("(max-width: 760px)");
const workspace = NexusWorkspace.createClient({
    onInvalid() {
        document.body.classList.add("initializing");
        $("workspace-startup-status").textContent = "Workspace closed. Reload to sign in again.";
        liveController?.abort();
        chats = [];
        active = null;
        closeWorkspaceNavigation();
        $("history-filter").value = "";
        $("conversation-status").textContent = "";
        $("active-conversation-title").textContent = "";
        $("active-conversation-title").hidden = true;
        $("settings-status").textContent = "";
        $("history-empty").hidden = true;
        $("history").replaceChildren();
        $("messages").replaceChildren();
        libraryRevision++;
        libraryRecords = [];
        libraryReady = false;
        scopeNeedsReview = false;
        $("document-filter").value = "";
        $("document-list").replaceChildren();
        $("document-empty").hidden = true;
        $("library-status").textContent = "";
        $("upload-status").textContent = "";
        $("documents").replaceChildren();
        $("scope-warning").hidden = true;
        $("question").value = "";
        $("agent-memory").checked = false;
        $("files").value = "";
        usageRevision++;
        clearUsage();
        $("usage-status").textContent = "";
        $("account-link").hidden = true;
        $("admin-link").hidden = true;
        $("notice").textContent = "";
        exportRevision++;
        $("export-status").textContent = "";
        for (const url of exportURLs) URL.revokeObjectURL(url);
        exportURLs.clear();
        clearImage();
    }
});

function element(tag, text, className) {
    const node = document.createElement(tag);
    if (text !== undefined) node.textContent = text;
    if (className) node.className = className;
    return node;
}

async function api(url, options = {}) {
    const response = await workspace.request(url, options);
    const data = await response.json();
    if (workspace.closed) throw new Error("Workspace closed.");
    if (!response.ok) {
        throw new Error(data.message || data.detail?.message || "Request failed: " + response.status);
    }
    return data;
}

const views = {
    chat: {title: "Nexumetria Assistant", content: "messages", focus: "question"},
    library: {title: "Knowledge library", content: "library-view", focus: "library-heading"},
    usage: {title: "Account usage", content: "usage-view", focus: "usage-heading"}
};

function setSidebarOpen(open, restoreFocus = false) {
    $("sidebar").hidden = !open;
    $("toggle-sidebar").setAttribute("aria-expanded", String(open));
    const drawer = open && compactLayout.matches;
    $("sidebar-backdrop").hidden = !drawer;
    $("workspace-main").inert = drawer;
    if (drawer) $("close-sidebar").focus();
    else if (restoreFocus) $("toggle-sidebar").focus();
}

function closeWorkspaceNavigation() {
    $("sidebar").hidden = true;
    $("sidebar-backdrop").hidden = true;
    $("workspace-main").inert = false;
    $("toggle-sidebar").setAttribute("aria-expanded", "false");
}

function setView(view, focus = true) {
    if (workspace.closed || !Object.hasOwn(views, view)) return;
    if (activeView !== view) {
        exportRevision++;
        $("export-status").textContent = "";
    }
    activeView = view;
    for (const [name, config] of Object.entries(views)) {
        $("nav-" + name).removeAttribute("aria-current");
        $(config.content).hidden = name !== view;
    }
    $("nav-" + view).setAttribute("aria-current", "page");
    $("composer").hidden = view !== "chat";
    $("view-title").textContent = views[view].title;
    updateConversationTitle();
    if (compactLayout.matches) setSidebarOpen(false);
    if (focus) $(views[view].focus).focus();
}

for (const view of Object.keys(views)) $("nav-" + view).onclick = () => setView(view);
$("open-library").onclick = () => setView("library");
$("toggle-sidebar").onclick = () => {
    setSidebarOpen($("sidebar").hidden, !$("sidebar").hidden);
};
$("close-sidebar").onclick = () => setSidebarOpen(false, true);
$("sidebar-backdrop").onclick = () => setSidebarOpen(false, true);
document.addEventListener("keydown", event => {
    if (event.key === "Escape" && compactLayout.matches && !$("sidebar").hidden) {
        event.preventDefault();
        setSidebarOpen(false, true);
    }
});
compactLayout.addEventListener("change", () => {
    if (!workspace.closed) setSidebarOpen(!compactLayout.matches,
        compactLayout.matches && $("sidebar").contains(document.activeElement));
});

function clearUsage() {
    $("usage-values").replaceChildren();
    $("usage-cards").replaceChildren();
    $("usage-note").textContent = "";
    $("usage-panel").hidden = true;
}

function usageNumber(value) {
    if (!Number.isSafeInteger(value) || value < 0) throw new Error("Invalid usage value.");
    return value.toLocaleString();
}

function usageDollars(value) {
    usageNumber(value);
    return (value / 1000000).toLocaleString("en-US", {
        style: "currency", currency: "USD", minimumFractionDigits: 2,
        maximumFractionDigits: 4
    });
}

function usageCard(label, used, limit, format = usageNumber) {
    const card = element("article", undefined, "usage-card");
    card.append(element("h2", label));
    card.append(element("strong", format(used)));
    if (limit > 0) {
        const progress = element("progress");
        progress.max = limit;
        progress.value = Math.min(used, limit);
        progress.setAttribute("aria-label", label + " allowance used");
        card.append(progress);
    }
    card.append(element("p", "Allowance: " + format(limit) +
        (used > limit ? " · exceeded" : ""), "muted"));
    return card;
}

async function loadUsage(force = false) {
    if (workspace.closed) return;
    if (!workspace.isolated) {
        clearUsage();
        $("refresh-usage").disabled = true;
        $("usage-status").textContent = "Account usage is available when isolated account workspaces are enabled.";
        $("usage-status").hidden = false;
        return;
    }
    if (usageEnabled === false && !force) return;
    const revision = ++usageRevision;
    $("refresh-usage").disabled = true;
    try {
        const report = await api("/api/v1/usage");
        if (workspace.closed || revision !== usageRevision) return;
        if (report.enabled === false) {
            usageEnabled = false;
            clearUsage();
            $("usage-status").textContent = "Usage reporting is disabled for this workspace.";
            $("usage-status").hidden = false;
            return;
        }
        if (report.enabled !== true) throw new Error("Invalid usage report.");
        const {daily, monthly, limits} = report;
        const number = usageNumber;
        const dollars = usageDollars;
        const rows = [
            ["Requests today", number(daily.requests) + " / " + number(limits.requests_per_day)],
            ["Requests this month", number(monthly.requests) + " / " + number(limits.requests_per_month)],
            ["Deep research today", number(daily.deep_research) + " / " + number(limits.research_per_day)],
            ["Deep research this month", number(monthly.deep_research) + " / " + number(limits.research_per_month)],
            ["Cloud calls today", number(daily.cloud_calls) + " / " + number(limits.cloud_calls_per_day)],
            ["Cloud calls this month", number(monthly.cloud_calls) + " / " + number(limits.cloud_calls_per_month)],
            ["Accounted tokens today", number(daily.accounted_tokens) + " / " + number(limits.tokens_per_day)],
            ["Accounted tokens this month", number(monthly.accounted_tokens) + " / " + number(limits.tokens_per_month)],
            ["Reported input tokens", number(monthly.input_tokens)],
            ["Reported output tokens", number(monthly.output_tokens)],
            ["Reported web calls", number(monthly.web_calls)],
            ["Estimated monthly cost", dollars(monthly.estimated_microusd) + " / " + dollars(limits.account_budget_microusd)]
        ];
        const note = "UTC resets. Estimates include reserved usage for " + number(monthly.uncertain_calls) +
            " unconfirmed call(s). Not an OpenAI invoice or guaranteed spending cap.";
        const cards = [
            usageCard("Requests today", daily.requests, limits.requests_per_day),
            usageCard("Requests this month", monthly.requests, limits.requests_per_month),
            usageCard("Cloud calls this month", monthly.cloud_calls, limits.cloud_calls_per_month),
            usageCard("Estimated monthly cost", monthly.estimated_microusd, limits.account_budget_microusd, dollars)
        ];
        const values = $("usage-values");
        values.replaceChildren();
        for (const [label, value] of rows) {
            values.append(element("dt", label), element("dd", value));
        }
        $("usage-cards").replaceChildren(...cards);
        $("usage-note").textContent = note;
        usageEnabled = true;
        $("usage-status").hidden = true;
        $("usage-panel").hidden = false;
    } catch {
        if (workspace.closed || revision !== usageRevision) return;
        clearUsage();
        $("usage-status").textContent = "Usage report unavailable. Refresh to retry.";
        $("usage-status").hidden = false;
    } finally {
        if (!workspace.closed && revision === usageRevision) $("refresh-usage").disabled = false;
    }
}
$("refresh-usage").onclick = () => loadUsage(true);

function save() {
    if (workspace.isolated || workspace.closed) return;
    if ($("remember").checked) {
        try { localStorage.setItem(key, JSON.stringify(chats)); }
        catch { $("notice").textContent = "Unable to save chats locally."; }
    }
}

function memoryHeaders(create = false) {
    if (workspace.isolated) return {"Content-Type": "application/json"};
    let token = localStorage.getItem(memoryKey);
    if (!token && create) {
        token = crypto.randomUUID();
        localStorage.setItem(memoryKey, token);
    }
    if (!token) throw new Error("Local memory key is unavailable.");
    return {"X-NexusAI-Memory": token, "Content-Type": "application/json"};
}

function researchHeaders(create = false) {
    if (workspace.isolated) return {};
    let token = localStorage.getItem(researchKey);
    if (!token && create) {
        token = crypto.randomUUID();
        localStorage.setItem(researchKey, token);
    }
    if (!token) throw new Error("Local research key is unavailable.");
    return {"X-NexusAI-Research": token};
}

async function ensureConversation(chat) {
    const headers = memoryHeaders(true);
    if (!chat.server_id) {
        const summary = await api("/api/v1/conversations", {
            method: "POST",
            headers,
            body: JSON.stringify({title: chat.title.slice(0, 100)})
        });
        chat.server_id = summary.id;
        save();
    }
    return headers;
}

async function restoreConversations() {
    if (!$("server-memory").checked || (!workspace.isolated && !localStorage.getItem(memoryKey))) return;
    busy = true;
    $("send").disabled = true;
    $("new-chat").disabled = true;
    try {
        const headers = memoryHeaders();
        const saved = await api("/api/v1/conversations", {headers});
        for (const summary of saved) {
            const existing = chats.find(chat => chat.server_id === summary.id);
            if (existing) continue;
            const detail = await api("/api/v1/conversations/" + summary.id, {headers});
            const messages = [];
            for (const turn of detail.turns) {
                messages.push({
                    role: "user", text: turn.question,
                    mode: turn.mode, document_id: turn.document_id || ""
                });
                messages.push({
                    role: "assistant", text: turn.response.answer,
                    citations: turn.response.citations || [],
                    web_results: turn.response.web_results || [],
                    elapsed_ms: turn.response.elapsed_ms,
                    research_saved: turn.response.research_saved,
                    routing: turn.response.routing,
                    agent_memory: turn.response.agent_memory,
                    agent_steps: turn.response.agent_steps || [],
                    agent_model_calls: turn.response.agent_model_calls || 0
                });
            }
            chats.push({
                id: crypto.randomUUID(), server_id: summary.id,
                title: summary.title, messages
            });
        }
        if (chats.length && (!current() || !current().messages.length)) {
            active = chats.find(chat => chat.messages.length)?.id || chats[0].id;
        }
        save();
    } catch (error) {
        $("notice").textContent = "Saved memory could not be restored: " + error.message;
    } finally {
        busy = false;
        $("send").disabled = false;
        $("new-chat").disabled = false;
        render();
    }
}

async function deleteSavedMemory() {
    if (workspace.isolated || localStorage.getItem(memoryKey)) {
        await api("/api/v1/conversations", {
            method: "DELETE", headers: memoryHeaders()
        });
    }
    if (!workspace.isolated) localStorage.removeItem(memoryKey);
    for (const chat of chats) delete chat.server_id;
}

function current() {
    return chats.find(chat => chat.id === active);
}

function newChat() {
    if (workspace.closed || busy) return;
    clearImage();
    $("agent-memory").checked = false;
    updateNotice();
    const chat = {
        id: crypto.randomUUID(),
        title: "New conversation",
        messages: []
    };
    chats.unshift(chat);
    active = chat.id;
    exportRevision++;
    $("export-status").textContent = "";
    $("history-filter").value = "";
    $("conversation-status").textContent = "";
    setView("chat", false);
    render();
    save();
    if (!document.body.classList.contains("initializing")) $("question").focus();
}

function updateConversationTitle() {
    const title = activeView === "chat" ? current()?.title : "";
    $("active-conversation-title").textContent = title || "";
    $("active-conversation-title").hidden = !title || title === "New conversation";
}

function history() {
    if (workspace.closed) return;
    updateConversationTitle();
    const filter = $("history-filter").value.trim().toLocaleLowerCase();
    const visible = chats.filter(chat => chat.title.toLocaleLowerCase().includes(filter));
    $("history").replaceChildren();
    for (const chat of visible) {
        const button = element("button", chat.title, "history-item");
        button.type = "button";
        button.title = chat.title;
        if (chat.id === active) {
            button.classList.add("selected");
            button.setAttribute("aria-current", "true");
        }
        button.disabled = busy;
        button.onclick = () => {
            if (busy || workspace.closed) return;
            clearImage();
            $("agent-memory").checked = false;
            updateNotice();
            active = chat.id;
            exportRevision++;
            $("export-status").textContent = "";
            setView("chat", false);
            render();
            $("question").focus();
        };
        $("history").append(button);
    }
    $("history-empty").hidden = visible.length !== 0;
    $("history-empty").textContent = filter ? "No matching conversations." : "No conversations yet.";
    $("rename-chat").disabled = busy || !current();
    $("delete-chat").disabled = busy || !current();
}

$("history-filter").oninput = history;

function formatDocumentSize(value) {
    if (!Number.isSafeInteger(value) || value < 0) return "";
    if (value < 1024) return value + " B";
    if (value < 1024 * 1024) return (value / 1024).toFixed(1) + " KiB";
    return (value / (1024 * 1024)).toFixed(1) + " MiB";
}

function renderLibrary() {
    if (workspace.closed) return;
    const filter = $("document-filter").value.trim().toLocaleLowerCase();
    const visible = libraryRecords.filter(doc => doc.filename.toLocaleLowerCase().includes(filter));
    $("document-list").replaceChildren();
    for (const doc of visible) {
        const row = element("article", undefined, "document-row");
        const info = element("div", undefined, "document-info");
        info.append(element("span", doc.format === "pdf" ? "PDF" : doc.format === "txt" ? "TXT" : "FILE", "file-type"));
        const name = element("div", undefined, "document-name");
        name.append(element("strong", doc.filename));
        const metadata = [formatDocumentSize(doc.size_bytes)];
        if (Number.isSafeInteger(doc.chunk_count) && doc.chunk_count >= 0) {
            metadata.push(doc.chunk_count.toLocaleString() + " indexed passages");
        }
        name.append(element("small", metadata.filter(Boolean).join(" · ") || "Indexed document"));
        info.append(name);
        const ask = element("button", "Ask about this");
        ask.type = "button";
        ask.setAttribute("aria-label", "Ask about " + doc.filename);
        ask.disabled = busy;
        ask.onclick = () => {
            if (workspace.closed || busy || !libraryReady) return;
            $("documents").value = doc.id;
            if ($("documents").value !== doc.id) return;
            scopeNeedsReview = false;
            $("mode").value = "documents";
            updateNotice();
            setView("chat");
        };
        row.append(info, ask);
        $("document-list").append(row);
    }
    $("document-empty").hidden = visible.length !== 0;
    $("document-empty").textContent = !libraryReady ? "Library unavailable. Refresh to retry."
        : filter ? "No documents match your search." : "No documents indexed yet. Add a PDF or TXT file to get started.";
}

function setDocumentScope(previous) {
    $("documents").replaceChildren(new Option("All documents", ""));
    for (const doc of libraryRecords) $("documents").append(new Option(doc.filename, doc.id));
    $("documents").value = previous;
    if (scopeNeedsReview || (previous && $("documents").selectedIndex === -1)) {
        // A failed refresh must never silently broaden a previously selected scope.
        scopeNeedsReview = true;
        $("documents").selectedIndex = -1;
    } else if ($("documents").selectedIndex === -1) {
        $("documents").value = "";
    }
}

async function loadLibrary() {
    if (workspace.closed) return;
    const revision = ++libraryRevision;
    $("refresh-library").disabled = true;
    try {
        const data = await api("/api/v1/documents");
        if (workspace.closed || revision !== libraryRevision) return;
        const docs = Array.isArray(data) ? data : (data.documents || data.items);
        if (!Array.isArray(docs)) throw new Error("Invalid catalogue.");
        const records = docs.map(record => {
            const doc = record.document || record;
            const id = doc.document_id || doc.id;
            if (typeof doc.filename !== "string" || !doc.filename || typeof id !== "string" || !id) {
                throw new Error("Invalid document record.");
            }
            return {id, filename: doc.filename, format: doc.format,
                size_bytes: doc.size_bytes, chunk_count: record.chunk_count};
        });
        if (new Set(records.map(doc => doc.id)).size !== records.length) {
            throw new Error("Duplicate document identifiers.");
        }
        const previous = $("documents").value;
        libraryRecords = records;
        libraryReady = true;
        setDocumentScope(previous);
        $("library-status").textContent = records.length + " indexed document" + (records.length === 1 ? "" : "s");
        renderLibrary();
        updateNotice();
    } catch {
        if (workspace.closed || revision !== libraryRevision) return;
        const previous = $("documents").value;
        libraryRecords = [];
        libraryReady = false;
        setDocumentScope(previous);
        $("library-status").textContent = "Unable to load documents.";
        renderLibrary();
        updateNotice();
    } finally {
        if (!workspace.closed && revision === libraryRevision) $("refresh-library").disabled = false;
    }
}

$("document-filter").oninput = renderLibrary;
$("refresh-library").onclick = loadLibrary;
$("documents").onchange = () => {
    scopeNeedsReview = $("documents").selectedIndex < 0;
    updateNotice();
};
$("upload-documents").onclick = () => {
    if (!workspace.closed && !busy && !libraryUploading) $("files").click();
};

async function upload(file) {
    const query = new URLSearchParams({filename: file.name});
    return api("/api/v1/documents?" + query, {
        method: "POST",
        headers: {"Content-Type": "application/octet-stream"},
        body: file
    });
}

function safeURL(value) {
    try {
        const url = new URL(value);
        return ["http:", "https:"].includes(url.protocol)
            ? url.href : null;
    } catch { return null; }
}

async function retain(source, button) {
    button.disabled = true;
    button.textContent = "Saving...";
    try {
        const url = safeURL(source.url);
        if (!url || !source.text) throw new Error("Invalid source");

        const content = [
            "External web evidence snapshot",
            "Title: " + (source.title || "Untitled source"),
            "URL: " + url,
            "Provider: " + (source.provider || "Web search"),
            "Retrieved: " + (source.retrieved_at || "Not recorded"),
            "",
            "Search result excerpt (not a verified full article):",
            source.text
        ].join("\n");

        const cleaned = content.replace(
            /[\u0000-\u0008\u000B\u000C\u000E-\u001F\u007F-\u009F]/g, ""
        );

        const digest = await crypto.subtle.digest(
            "SHA-256", new TextEncoder().encode(cleaned)
        );
        const hash = Array.from(new Uint8Array(digest))
            .map(value => value.toString(16).padStart(2, "0")).join("");

        await upload(new File(
            [cleaned], `web-source-${hash.slice(0, 24)}.txt`,
            {type: "text/plain"}
        ));
        button.textContent = "Saved to knowledge";
        await loadLibrary();
    } catch (error) {
        button.textContent = "Retry save";
        button.disabled = false;
        $("notice").textContent = error.message;
    } finally {
        void loadUsage();
    }
}

function sourceCard(source) {
    const card = element("div", undefined, "source");
    const citation = source.source_id ? `[${source.source_id}] ` : "";
    card.append(element("strong",
        citation + (source.title || source.filename || "Source")));

    if (source.retrieved_at) {
        card.append(element("p", "Researched: " + source.retrieved_at, "muted"));
    }
    if (source.page_number) {
        card.append(element("p", `Page ${source.page_number}`, "muted"));
    }

    const url = safeURL(source.url);
    if (url) {
        const link = element("a", "Open original source");
        link.href = url;
        link.target = "_blank";
        link.rel = "noopener noreferrer";
        card.append(link);
    }

    card.append(element("p", source.text || ""));

    if (url && source.text) {
        const button = element("button", "Save to knowledge");
        button.onclick = () => retain(source, button);
        card.append(button);
    }
    return card;
}

// Explicit conversion verbs plus a closed format vocabulary; general questions
// about Office software or conversions continue to the normal conversation path.
const EXPORT_FORMATS = Object.freeze({
    pdf: "PDF", docx: "Word (.docx)", xlsx: "Excel (.xlsx)", pptx: "PowerPoint (.pptx)",
    rtf: "Rich text (.rtf)", csv: "CSV (.csv)", txt: "Plain text (.txt)", eml: "Email (.eml)"
});
function answerExportFormat(value) {
    if (typeof value !== "string") return null;
    const request = value.trim().replace(/^please\s+/iu, "")
        .replace(/[.!?]+$/u, "").replace(/\s+please$/iu, "").replace(/\s+/gu, " ").toLowerCase();
    const match = /^(?:convert|export|save|download)(?: (?:this|that|it|(?:the )?(?:last|previous) (?:answer|response)|(?:this|the) (?:answer|response)))? (?:to|as|in|into) (?:an? )?(.+)$/u.exec(request) ||
        /^(?:download (?:the )?|make (?:it|this|that) an? )(.+)$/u.exec(request);
    if (!match) return null;
    const type = match[1].replace(/^(?:microsoft|ms) /u, "").replace(/^\./u, "").replace(/ file$/u, "");
    if (/^pdf(?: document)?$/u.test(type)) return "pdf";
    if (/^(?:word(?: (?:doc|docx|document))?|docx?|wordprocessing document)$/u.test(type)) return "docx";
    if (/^(?:excel(?: (?:xlsx?|spreadsheet|workbook))?|xlsx?|spreadsheet|workbook)$/u.test(type)) return "xlsx";
    if (/^(?:power ?point(?: (?:pptx?|presentation|slides))?|pptx?|presentation|slides)$/u.test(type)) return "pptx";
    if (/^(?:rtf|rich text(?: document)?)$/u.test(type)) return "rtf";
    if (/^(?:csv|comma[- ]separated values)$/u.test(type)) return "csv";
    if (/^(?:txt|(?:plain )?text(?: document)?)$/u.test(type)) return "txt";
    if (/^(?:eml|outlook(?: (?:email|message))?|email(?: message)?)$/u.test(type)) return "eml";
    return null;
}

function completedAnswer(message) {
    return message?.role === "assistant" && !message.incomplete &&
        typeof message.text === "string" && Boolean(message.text.trim());
}

async function exportAnswer(chat, message, format = "pdf") {
    if (!Object.hasOwn(EXPORT_FORMATS, format) || workspace.closed || busy || exportingAnswer || activeView !== "chat" ||
        document.body.classList.contains("initializing") ||
        !chat || chat !== current() || !chat.messages.includes(message)) return false;
    const status = $("export-status");
    if (!completedAnswer(message)) {
        status.textContent = "Choose a completed answer to export.";
        return false;
    }
    const revision = exportRevision;
    const stillCurrent = () => revision === exportRevision && !workspace.closed && !busy && activeView === "chat" &&
        chat === current() && chat.messages.includes(message);
    exportingAnswer = true;
    const label = EXPORT_FORMATS[format];
    status.textContent = "Preparing your " + label + " file…";
    try {
        // Do not release a stale tab's previously rendered answer after session loss.
        await workspace.verify();
        if (!stillCurrent()) return false;
        if (format === "pdf" ? typeof NexusAnswerPDF === "undefined" : typeof NexusAnswerOffice === "undefined") {
            throw new Error("Reload the workspace to enable file export.");
        }
        const blob = format === "pdf" ? NexusAnswerPDF.create(chat.title, message, NexusMarkdown)
            : NexusAnswerOffice.create(format, chat.title, message, NexusMarkdown);
        if (!stillCurrent()) return false;
        const url = URL.createObjectURL(blob);
        exportURLs.add(url);
        const link = element("a");
        try {
            link.href = url;
            link.download = format === "pdf" ? NexusAnswerPDF.filename(chat.title) : NexusAnswerOffice.filename(chat.title, format);
            document.body.append(link);
            link.click();
            status.textContent = label + " prepared. Check your browser’s downloads.";
        } finally {
            link.remove();
            setTimeout(() => {
                if (exportURLs.delete(url)) URL.revokeObjectURL(url);
            }, 30000);
        }
        return true;
    } catch (error) {
        if (stillCurrent()) {
            status.textContent = label + " export unavailable. " +
                (typeof error?.message === "string" ? error.message : "Please retry.");
        }
        return false;
    } finally {
        exportingAnswer = false;
    }
}

function renderMessage(message) {
    const node = element("article", undefined, message.role);

    if (message.role === "user") {
        node.textContent = message.text;
        return node;
    }

    node.append(element("strong", "Nexumetria"));

    const answer = element("div", undefined, "answer");
    if (message.incomplete) {
        node.append(element("p", message.incomplete, "muted"));
        answer.classList.add("live-text");
        answer.textContent = message.text;
    } else {
        NexusMarkdown.render(answer, message.text, message.citations || []);
    }

    node.append(answer);


    const sources = [...(message.citations || [])];
    for (const item of message.web_results || []) {
        if (!sources.some(source => source.url && source.url === item.url)) {
            sources.push(item);
        }
    }
    if (sources.length) {
        const details = element("details");
        details.append(element("summary", `${sources.length} source records`));
        for (const source of sources) details.append(sourceCard(source));
        node.append(details);
    }

    if (message.routing) {
        const routes = {
            general_default: "General conversation · no specific tool or search request",
            document_selection: "My documents · selected document scope",
            document_intent: "My documents · document-related request",
            web_intent: "Web research · public search or recent news request",
            computation_intent: "AI agent · native calculation or statistics",
            mcp_intent: "AI agent · MCP unit conversion",
            agent_followup: message.routing.mode === "agent_mcp"
                ? "AI agent · MCP follow-up" : "AI agent · native tool follow-up"
        };
        const description = Object.hasOwn(routes, message.routing.reason)
            ? routes[message.routing.reason] : "Intelligent routing";
        node.append(element("p", "Routed to: " + description, "muted"));
    }

    if (message.agent_memory) {
        const {prior_turns, prior_tool_results} = message.agent_memory;
        const label = prior_turns > 0
            ? `Agent memory: ${prior_turns} earlier turn(s) · ${prior_tool_results} completed tool result(s)`
            : "Agent memory: new context saved";
        node.append(element("p", label, "muted"));
    }

    if (message.agent_model_calls > 0) {
        const steps = Array.isArray(message.agent_steps) ? message.agent_steps : [];
        const details = element("details", undefined, "agent-trace");
        details.append(element("summary",
            `Agent: ${steps.length} tool attempts · ${message.agent_model_calls} model calls`));
        for (const step of steps) {
            const card = element("div", undefined, "agent-step");
            card.append(element("strong",
                `${step.tool === "convert_units" ? "MCP · convert_units" : step.tool} · ${step.status === "completed" ? "Completed" : "Rejected"}`));
            card.append(element("pre", step.arguments));
            card.append(element("pre", step.result));
            details.append(card);
        }
        node.append(details);
    }
    if (message.research_saved) {
        node.append(element("p", "Research saved to your local research library.", "muted"));
    }
    if (message.elapsed_ms !== undefined) {
        node.append(element("p",
            `Completed in ${(message.elapsed_ms / 1000).toFixed(2)} s`,
            "muted"));
    }
    const copy = element("button", "Copy answer");
    copy.onclick = async () => {
        try {
            await navigator.clipboard.writeText(message.text);
            copy.textContent = "Copied";
        } catch {
            copy.textContent = "Copy unavailable";
        }
    };
    const actions = element("div", undefined, "answer-actions");
    copy.type = "button";
    actions.append(copy);
    if (completedAnswer(message)) {
        const pdf = element("button", "Download PDF");
        pdf.type = "button";
        const chat = current();
        pdf.onclick = async () => {
            if (busy || exportingAnswer || workspace.closed) return;
            pdf.disabled = true;
            try { await exportAnswer(chat, message); }
            finally { if (!workspace.closed) pdf.disabled = false; }
        };
        actions.append(pdf);
        const group = element("div", undefined, "answer-export-form");
        const formats = element("select");
        formats.setAttribute("aria-label", "Answer export format");
        formats.append(new Option("Other formats…", ""));
        for (const [format, label] of Object.entries(EXPORT_FORMATS)) {
            if (format !== "pdf") formats.append(new Option(label, format));
        }
        formats.value = "";
        const download = element("button", "Download");
        download.type = "button";
        download.setAttribute("aria-label", "Download selected answer format");
        download.disabled = true;
        const update = () => { download.disabled = !formats.value || workspace.closed; };
        formats.onchange = update;
        download.onclick = async () => {
            const format = formats.value;
            if (!format || busy || exportingAnswer || workspace.closed) return;
            download.disabled = formats.disabled = true;
            try { await exportAnswer(chat, message, format); }
            finally {
                if (!workspace.closed) {
                    formats.disabled = false;
                    update();
                }
            }
        };
        group.append(formats, download);
        actions.append(group);
    }
    node.append(actions);
    return node;
}

function render() {
    if (workspace.closed) return;
    history();
    renderLibrary();
    $("upload-documents").disabled = busy || libraryUploading;
    const container = $("messages");
    container.replaceChildren();

    if (!current()?.messages.length) {
        const welcome = element("div", undefined, "welcome");
        welcome.append(element("h1", "What would you like to explore?"));
        welcome.append(element("p",
            "Ask a question, work with your documents, or explore the web in one intelligence workspace.",
            "muted"));

        const suggestions = element("div", undefined, "suggestions");
        for (const [label, detail, question, mode] of [
            ["Explore a topic", "Get an explanation or develop an idea.", "Explain agentic AI in simple terms.", "general"],
            ["Research the web", "Find recent information with sources.", "What are the latest developments in artificial intelligence?", "web"],
            ["Understand my documents", "Work with your indexed knowledge.", "Summarise the key findings in my documents.", "documents"],
            ["Help me code", "Discuss a design or technical problem.", "Explain how to design a Python REST API.", "general"]
        ]) {
            const button = element("button");
            button.type = "button";
            button.append(element("strong", label), element("small", detail));
            button.disabled = busy;
            button.onclick = () => {
                if (workspace.closed || busy) return;
                $("question").value = question;
                $("mode").value = mode;
                updateNotice();
                $("question").focus();
            };
            suggestions.append(button);
        }
        welcome.append(suggestions);
        container.append(welcome);
    } else {
        for (const message of current().messages) {
            container.append(renderMessage(message));
        }
    }

    if (busy) {
        if (liveController) {
            const draft = element("article", undefined, "assistant");
            draft.append(element("strong", "Nexumetria"));
            draft.append(element("p", "Generating…", "muted"));
            draft.append(element("div", liveText, "live-text"));
            draft.id = "live-draft";
            container.append(draft);
        } else {
            container.append(element("p", "Nexumetria is processing your request...", "muted"));
        }
    }
    container.scrollTop = container.scrollHeight;
}

function updateDraft(delta) {
    liveText += delta;
    if (liveFrame !== null) return;
    liveFrame = requestAnimationFrame(() => {
        liveFrame = null;
        const draft = $("live-draft");
        if (!draft) return;
        const container = $("messages");
        const nearBottom = container.scrollHeight - container.scrollTop - container.clientHeight < 100;
        draft.querySelector(".live-text").textContent = liveText;
        if (nearBottom) container.scrollTop = container.scrollHeight;
    });
}

$("stop").onclick = () => {
    if (liveController) {
        $("stop").disabled = true;
        liveController.abort();
    }
};

function clearImage() {
    if (pendingImageURL) URL.revokeObjectURL(pendingImageURL);
    pendingImageURL = null;
    pendingImage = null;
    $("vision-file").value = "";
    $("vision-thumbnail").removeAttribute("src");
    $("vision-filename").textContent = "";
    $("vision-preview").hidden = true;
}

async function normalizeImage(file) {
    // Decode in the browser, not on the Python server. Only the normalised
    // pixels (not the original image file) are sent for analysis.
    const bitmap = await createImageBitmap(file, {imageOrientation: "from-image"});
    try {
        if (!bitmap.width || !bitmap.height
            || Math.max(bitmap.width, bitmap.height) > 8192
            || bitmap.width * bitmap.height > 16_000_000) {
            throw new Error("Image dimensions exceed the supported limit.");
        }
        const canvas = document.createElement("canvas");
        const context = canvas.getContext("2d", {alpha: false});
        if (!context) throw new Error("Image preparation is not available.");
        let scale = Math.min(1, 3072 / Math.max(bitmap.width, bitmap.height));
        for (let attempt = 0; attempt < 6; attempt++) {
            canvas.width = Math.max(1, Math.floor(bitmap.width * scale));
            canvas.height = Math.max(1, Math.floor(bitmap.height * scale));
            context.fillStyle = "#fff";
            context.fillRect(0, 0, canvas.width, canvas.height);
            context.drawImage(bitmap, 0, 0, canvas.width, canvas.height);
            const png = await new Promise(resolve => canvas.toBlob(resolve, "image/png"));
            if (png && png.type === "image/png" && png.size <= 8 * 1024 * 1024) {
                return png;
            }
            scale *= 0.75;
        }
        throw new Error("Unable to prepare PNG within the upload limit.");
    } finally {
        bitmap.close();
    }
}

function encodeImage(file) {
    return new Promise((resolve, reject) => {
        const reader = new FileReader();
        reader.onerror = () => reject(new Error("Unable to read the image."));
        reader.onabort = () => reject(new Error("Image reading cancelled."));
        reader.onload = () => {
            if (typeof reader.result !== "string" || !reader.result.includes(",")) {
                reject(new Error("Unable to encode the image."));
                return;
            }
            resolve(reader.result.slice(reader.result.indexOf(",") + 1));
        };
        reader.readAsDataURL(file);
    });
}

$("attach-image").onclick = () => {
    if (!busy) $("vision-file").click();
};
$("vision-file").onchange = event => {
    const file = event.target.files[0];
    if (busy || !file) return;
    if (!["image/jpeg", "image/png", "image/webp"].includes(file.type)
        || file.size > 8 * 1024 * 1024 || !file.size) {
        clearImage();
        $("notice").textContent = "Choose a static JPEG, PNG or WebP image up to 8 MiB.";
        return;
    }
    clearImage();
    pendingImage = file;
    pendingImageURL = URL.createObjectURL(file);
    $("vision-thumbnail").src = pendingImageURL;
    $("vision-filename").textContent = file.name;
    $("vision-preview").hidden = false;
    $("mode").value = "vision";
    updateNotice();
    $("question").focus();
};
$("remove-image").onclick = () => {
    clearImage();
    updateNotice();
};

function updateNotice() {
    const mode = $("mode").value;
    if (mode !== "vision" && pendingImage) clearImage();
    const notices = {
        vision: "Attach a JPEG, PNG or WebP up to 8 MiB. Your browser converts it to a single PNG frame. Pixels and your question go to the cloud model, without web tools. Images are not saved to Nexumetria; text may be saved in browser history. Avoid sensitive images.",
        documents: "Document mode uses local retrieval. If cloud AI is enabled, selected excerpts go to the AI provider for answering, not to its search tools.",
        combined: "Combined research sends your current question to public web search. Selected document excerpts may go to the cloud AI provider separately, without web search tools. Avoid sensitive questions.",
        web: "Web research may send your question and recent web/automatic conversation turns to the AI provider and search engines. General-only and document history is excluded. Avoid sensitive information.",
        smart: "Selects general chat, documents, public web search or read-only tools locally. A selected document takes priority. Public search requests may send your question and eligible web history to search providers. General chat may reuse eligible general and web history. Avoid sensitive information. Use dedicated modes for combined or deep research.",
        auto: "Automatic web research may send your question and recent web/automatic conversation turns to the AI provider and search engines. General-only and document history is excluded. Avoid sensitive information.",
        research: "Deep research uses two public search passes (up to six search calls total) and a separate synthesis request. Saving is optional. Do not include sensitive information.",
        research_library: "Search saved research from the last 30 days using local semantic retrieval. Matching summaries go to the cloud model without web tools. No live refresh is performed.",
        agent: "Uses your current question and up to three local calculation or statistics tool attempts, with up to four paid cloud model calls. No files or web search. Prior agent context is sent only when agent memory is enabled.",
        agent_native: "Native function calling uses up to three read-only local calculation or statistics attempts and four paid cloud calls. No files or web search. Prior agent context is sent only when agent memory is enabled.",
        agent_mcp: "Uses native tools and the bundled read-only MCP unit converter. Up to three tool attempts and four paid cloud calls. Only validated conversion arguments go to the local MCP process; no files or web search. Prior agent context is sent only when agent memory is enabled.",
        general: "General cloud chat may send recent general and web conversation context to the AI provider, without web tools. AI answers may contain errors."
    };
    const scopedMode = ["documents", "combined", "smart"].includes(mode);
    $("document-scope").hidden = !scopedMode;
    $("scope-warning").hidden = !scopedMode || !scopeNeedsReview;
    $("save-research-label").hidden = mode !== "research";
    if (mode !== "research") $("save-research").checked = false;
    const agentMode = ["smart", "agent", "agent_native", "agent_mcp"].includes(mode);
    $("agent-memory-label").hidden = !agentMode || !agentMemoryAvailable;
    $("agent-memory").disabled = !$("server-memory").checked || !agentMemoryAvailable;
    if ($("agent-memory").disabled) $("agent-memory").checked = false;
    $("notice").textContent = workspace.isolated && mode === "vision"
        ? "Image pixels and your question go to the cloud model, without web tools. Image turns are not persisted in your account. Avoid sensitive images."
        : notices[mode] || notices.general;
    if (scopedMode && scopeNeedsReview) {
        $("notice").textContent += " Your previous document selection is unavailable. Choose a document scope before sending.";
    }
    if (agentMode && agentMemoryAvailable) {
        if ($("agent-memory").checked) {
            $("notice").textContent += " Agent memory sends up to four previous opted-in same-mode agent turns and completed tool results from this conversation to the cloud model, increasing input token use. Avoid sensitive information.";
        } else if (!$("server-memory").checked) {
            $("notice").textContent += " Enable server memory to use agent memory.";
        }
    }
}

$("chat-form").onsubmit = async event => {
    event.preventDefault();
    const question = $("question").value.trim();
    if (!question || busy || exportingAnswer || workspace.closed || !current() ||
        document.body.classList.contains("initializing")) return;

    const chat = current();
    // Exact, local export commands never enter the model/tool/usage path.
    const format = answerExportFormat(question);
    if (format) {
        const latest = [...chat.messages].reverse().find(message => message.role === "assistant");
        if (pendingImage) {
            $("export-status").textContent = "Remove the attached image before exporting an answer.";
        } else if (!completedAnswer(latest)) {
            $("export-status").textContent = "There is no completed answer to export. Ask a question first.";
        } else if (await exportAnswer(chat, latest, format)) {
            if (current() === chat && $("question").value.trim() === question) $("question").value = "";
        }
        return;
    }
    $("export-status").textContent = "";
    const mode = $("mode").value;
    if (["documents", "combined", "smart"].includes(mode) && scopeNeedsReview) {
        $("notice").textContent = "Choose a document scope before sending.";
        $("documents").focus();
        return;
    }
    const image = mode === "vision" ? pendingImage : null;
    if (mode === "vision" && !image) {
        $("notice").textContent = "Attach an image before sending.";
        return;
    }
    const saveResearch = mode === "research" && $("save-research").checked;
    const useAgentMemory = ["smart", "agent", "agent_native", "agent_mcp"].includes(mode)
        && agentMemoryAvailable && $("server-memory").checked && $("agent-memory").checked;
    const documentId = ["documents", "combined", "smart"].includes(mode)
        ? $("documents").value : "";

    const previous = [...chat.messages].reverse().find(
        message => message.role === "user"
            && !message.incomplete
            && message.mode === mode
            && message.document_id === documentId
    );

    const userMessage = {
        role: "user", text: image ? question + "\n[Image attached]" : question,
        mode, document_id: documentId, incomplete: true
    };
    chat.messages.push(userMessage);

    if (chat.title === "New conversation") {
        chat.title = question.slice(0, 42);
    }

    $("question").value = "";
    clearImage();
    busy = true;
    $("send").disabled = true;
    $("new-chat").disabled = true;
    render();
    save();

    try {
        let result;
        if (image) {
            result = await api("/api/v1/vision", {
                method: "POST",
                headers: {"Content-Type": "application/json"},
                body: JSON.stringify({
                    question, media_type: "image/png",
                    image_base64: await encodeImage(await normalizeImage(image))
                })
            });
        } else {
            const payload = {
                question,
                mode: mode === "auto" ? "general" : mode,
                top_k: 5
            };
            if (mode === "auto") payload.auto_search = true;

            if (documentId && ["documents", "combined", "smart"].includes(mode)) {
                payload.document_id = documentId;
            }
            if (previous && !["web", "auto", "combined", "research", "research_library", "agent", "agent_native", "agent_mcp", "smart"].includes(mode)) {
                payload.previous_question = previous.text.slice(0, 400);
            }
            let headers = {"Content-Type": "application/json"};
            if ($("server-memory").checked) {
                headers = await ensureConversation(chat);
                payload.conversation_id = chat.server_id;
                if (useAgentMemory) payload.agent_memory = true;
            }

            if (saveResearch) {
                payload.save_research = true;
                headers = {...headers, ...researchHeaders(true)};
            } else if (mode === "research_library") {
                headers = {...headers, ...researchHeaders(true)};
            }

            const options = {
                method: "POST",
                headers,
                body: JSON.stringify(payload)
            };
            if (mode === "general" && cloudStreaming) {
                liveController = new AbortController();
                liveText = "";
                $("stop").hidden = false;
                $("stop").disabled = false;
                render();
                const response = await workspace.request("/api/v1/chat/stream", {
                    ...options, cache: "no-store", signal: liveController.signal
                });
                if (!response.ok) {
                    const problem = await response.json().catch(() => ({}));
                    throw new Error(problem.message || "Request failed: " + response.status);
                }
                result = await NexusStream.consume(response, updateDraft);
            } else {
                result = await api("/api/v1/chat", options);
            }
        }

        delete userMessage.incomplete;
        chat.messages.push({
            role: "assistant",
            text: result.answer,
            citations: result.citations || [],
            web_results: result.web_results || [],
            elapsed_ms: result.elapsed_ms,
            research_saved: result.research_saved,
            routing: result.routing,
            agent_memory: result.agent_memory,
            agent_steps: result.agent_steps || [],
            agent_model_calls: result.agent_model_calls || 0
        });
    } catch (error) {
        userMessage.incomplete = true;
        const stopped = liveController?.signal.aborted;
        chat.messages.push({
            role: "assistant",
            text: liveText || (stopped ? "Generation stopped." : "Unable to complete the request. " + error.message),
            incomplete: stopped ? "Stopped — incomplete response" : "Interrupted — " + error.message
        });
    } finally {
        if (liveFrame !== null) cancelAnimationFrame(liveFrame);
        liveFrame = null;
        liveController = null;
        liveText = "";
        $("stop").hidden = true;
        $("stop").disabled = false;
        busy = false;
        $("send").disabled = false;
        $("new-chat").disabled = false;
        render();
        save();
        if (!workspace.closed && activeView === "chat" && !$("workspace-main").inert) $("question").focus();
        void loadUsage();
    }
};

$("question").onkeydown = event => {
    if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
        event.preventDefault();
        $("chat-form").requestSubmit();
    }
};

$("files").onchange = async event => {
    if (workspace.closed || busy || libraryUploading) {
        event.target.value = "";
        return;
    }
    libraryUploading = true;
    $("upload-documents").disabled = true;
    let uploaded = 0;
    let failed = 0;
    const selected = Array.from(event.target.files);
    $("upload-status").textContent = selected.length ? "Indexing selected files…" : "";
    try {
        for (const file of selected) {
            if (workspace.closed) break;
            try {
                await upload(file);
                if (workspace.closed) break;
                uploaded++;
            } catch {
                failed++;
            }
        }
        if (!workspace.closed) {
            await loadLibrary();
            if (!workspace.closed && selected.length) {
                $("upload-status").textContent = uploaded + " indexed · " + failed +
                    " failed." + (failed ? " Check file type, size and workspace limits before retrying." : "");
            }
            void loadUsage();
        }
    } finally {
        event.target.value = "";
        libraryUploading = false;
        $("upload-documents").disabled = busy || workspace.closed;
    }
};

$("mode").onchange = updateNotice;
$("agent-memory").onchange = updateNotice;
$("clear-research").onclick = async () => {
    if (workspace.closed || busy || !confirm("Delete all saved research in this workspace? Chat history is not affected.")) return;
    if (!workspace.isolated && !localStorage.getItem(researchKey)) {
        $("settings-status").textContent = "There is no saved research key on this device.";
        return;
    }
    lockConversationActions(true);
    $("clear-research").disabled = true;
    try {
        const response = await workspace.request("/api/v1/research-library", {
            method: "DELETE",
            headers: researchHeaders(),
            cache: "no-store"
        });
        if (workspace.closed || !response.ok) throw new Error("Unable to clear saved research.");
        if (!workspace.isolated) localStorage.removeItem(researchKey);
        $("settings-status").textContent = "Saved research cleared.";
    } catch {
        if (!workspace.closed) $("settings-status").textContent = "Unable to clear saved research.";
    } finally {
        if (!workspace.closed) {
            lockConversationActions(false);
            $("clear-research").disabled = false;
            render();
        }
    }
};
$("new-chat").onclick = newChat;
$("remember").onchange = async () => {
    if (workspace.isolated || workspace.closed) return;
    if (busy) {
        $("remember").checked = !$("remember").checked;
        return;
    }
    if ($("remember").checked) {
        save();
        return;
    }
    if ($("server-memory").checked) {
        $("remember").checked = true;
        $("settings-status").textContent = "Disable server memory before disabling saved chats.";
        return;
    }
    localStorage.removeItem(key);
};

$("server-memory").onchange = async () => {
    if (workspace.isolated || workspace.closed) return;
    if (busy) {
        $("server-memory").checked = !$("server-memory").checked;
        return;
    }
    if ($("server-memory").checked) {
        $("remember").checked = true;
        try {
            memoryHeaders(true);
            save();
            updateNotice();
            $("settings-status").textContent = "New successful turns will be saved locally on the server. Earlier chats are not uploaded.";
        } catch (error) {
            $("server-memory").checked = false;
            $("settings-status").textContent = error.message;
        }
        return;
    }
    if (!confirm("Delete server conversation memory? Browser chat history will be kept.")) {
        $("server-memory").checked = true;
        return;
    }
    lockConversationActions(true);
    $("server-memory").disabled = true;
    try {
        await deleteSavedMemory();
        save();
    } catch (error) {
        $("server-memory").checked = true;
        $("settings-status").textContent = error.message;
    } finally {
        if (!workspace.closed) {
            lockConversationActions(false);
            $("server-memory").disabled = false;
            render();
            updateNotice();
        }
    }
};

function lockConversationActions(value) {
    busy = value;
    $("send").disabled = value;
    $("new-chat").disabled = value;
    $("upload-documents").disabled = value || libraryUploading;
    history();
    renderLibrary();
}

$("rename-chat").onclick = async () => {
    if (workspace.closed || busy || !current()) return;
    const chat = current();
    const title = prompt("Conversation name:", chat.title)?.trim().slice(0, 100);
    if (!title) return;
    lockConversationActions(true);
    try {
        if (chat.server_id) {
            await api("/api/v1/conversations/" + chat.server_id, {
                method: "PATCH", headers: memoryHeaders(),
                body: JSON.stringify({title})
            });
        }
        if (workspace.closed) return;
        chat.title = title;
        save();
        $("conversation-status").textContent = "Conversation renamed.";
    } catch {
        if (!workspace.closed) $("conversation-status").textContent = "Unable to rename the conversation.";
    } finally {
        if (!workspace.closed) {
            lockConversationActions(false);
            render();
        }
    }
};

$("delete-chat").onclick = async () => {
    if (workspace.closed || busy || !current() || !confirm("Delete this conversation and its saved memory?")) return;
    const chat = current();
    lockConversationActions(true);
    try {
        if (chat.server_id) {
            await api("/api/v1/conversations/" + chat.server_id, {
                method: "DELETE", headers: memoryHeaders()
            });
        }
        if (workspace.closed) return;
        clearImage();
        updateNotice();
        chats = chats.filter(candidate => candidate.id !== chat.id);
        active = chats[0]?.id || null;
        exportRevision++;
        $("export-status").textContent = "";
        $("history-filter").value = "";
        $("conversation-status").textContent = "Conversation deleted.";
        save();
    } catch {
        if (!workspace.closed) $("conversation-status").textContent = "Unable to delete the conversation.";
    } finally {
        if (!workspace.closed) {
            lockConversationActions(false);
            if (!active) {
                newChat();
                $("conversation-status").textContent = "Conversation deleted.";
            } else render();
        }
    }
};

$("clear").onclick = async () => {
    if (workspace.closed || busy || !confirm("Clear conversation history and stored memory? Documents will not be deleted.")) return;
    lockConversationActions(true);
    try {
        await deleteSavedMemory();
        if (workspace.closed) return;
        if (!workspace.isolated) {
            $("server-memory").checked = false;
            localStorage.removeItem(key);
        }
        chats = [];
        active = null;
        exportRevision++;
        $("export-status").textContent = "";
        $("settings-status").textContent = "Conversation history cleared.";
    } catch {
        if (!workspace.closed) $("settings-status").textContent = "Unable to clear conversation history.";
    } finally {
        if (!workspace.closed) {
            lockConversationActions(false);
            if (!active) newChat();
            else render();
        }
    }
};

async function initializeWorkspace() {
    try {
        await workspace.initialize();
        if (workspace.isolated) {
            $("remember").checked = false;
            $("remember-label").hidden = true;
            $("server-memory").checked = true;
            $("server-memory").disabled = true;
            $("server-memory-label").textContent = "Save chats to your account";
            $("account-link").hidden = false;
            workspace.request("/api/v1/admin/context").then(response => {
                if (!workspace.closed && response.ok) $("admin-link").hidden = false;
            }).catch(() => {});
            if (typeof BroadcastChannel !== "undefined") {
                const channel = new BroadcastChannel("nexusai-workspace-session");
                channel.onmessage = () => workspace.invalidate();
            }
            const verify = () => {
                if (!workspace.closed && document.visibilityState === "visible") {
                    workspace.verify().catch(() => {});
                }
            };
            document.addEventListener("visibilitychange", verify);
            window.addEventListener("pageshow", event => { if (event.persisted) verify(); });
            setInterval(verify, 30000);
        } else {
            try {
                const stored = localStorage.getItem(key);
                if (stored) {
                    chats = JSON.parse(stored);
                    $("remember").checked = true;
                }
                if (localStorage.getItem(memoryKey)) {
                    $("remember").checked = true;
                    $("server-memory").checked = true;
                }
            } catch { chats = []; }
        }

        if (chats.length) {
            active = chats[0].id;
            render();
        } else {
            newChat();
        }

        api("/health").then(() => {
            if (workspace.closed) return;
            $("health").textContent = workspace.isolated ? "Private workspace online" : "Local API online";
            $("health").dataset.state = "online";
        }).catch(() => {
            if (workspace.closed) return;
            $("health").textContent = "API unavailable";
            $("health").dataset.state = "unavailable";
        });
        api("/api/v1/chat/capabilities").then(capabilities => {
            if (workspace.closed) return;
            cloudStreaming = capabilities.cloud_streaming === true;
            agentMemoryAvailable = capabilities.agent_memory === true;
            $("mode").querySelector('option[value="agent"]').disabled = capabilities.agent !== true;
            $("mode").querySelector('option[value="agent_native"]').disabled = capabilities.agent_native !== true;
            $("mode").querySelector('option[value="agent_mcp"]').disabled = capabilities.agent_mcp !== true;
            $("account-link").hidden = !workspace.isolated && capabilities.private_accounts !== true;
            updateNotice();
        }).catch(() => {
            cloudStreaming = false;
            agentMemoryAvailable = false;
            updateNotice();
        });

        await loadLibrary();
        await restoreConversations();
        await loadUsage();
        if (workspace.isolated) await workspace.verify();
        if (workspace.closed) return;
        updateNotice();
        setSidebarOpen(!compactLayout.matches);
        document.body.classList.remove("initializing");
    } catch {
        workspace.invalidate();
    }
}

initializeWorkspace();
