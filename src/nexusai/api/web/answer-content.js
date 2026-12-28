"use strict";

// Shared bounded answer representation. Only the safe Markdown DOM and
// verified source metadata are consumed; no HTML or resource is fetched.
const NexusAnswerContent = (() => {
    const MAX_TEXT = 64000, MAX_SOURCES = 100, MAX_METADATA = 24000;
    const clean = value => String(value ?? "").replace(
        /[\u0000-\u0008\u000B\u000C\u000E-\u001F\u007F-\u009F]/gu, ""
    ).replace(/\r\n?/gu, "\n").replace(/\t/gu, "    ");

    function filename(title, extension) {
        const stem = clean(title).normalize("NFKD").replace(/[^A-Za-z0-9]+/gu, "-")
            .replace(/^-+|-+$/gu, "").slice(0, 70).replace(/-+$/u, "");
        return "Nexumetria-" + (stem || "Answer") + "." + extension;
    }

    function safeURL(value) {
        if (typeof value !== "string" || value.length > 4096 ||
            /[\s\u0000-\u001f\u007f]/u.test(value)) return "";
        try {
            const url = new URL(value);
            return ["https:", "http:"].includes(url.protocol) && !url.username &&
                !url.password && url.hostname ? url.href : "";
        } catch { return ""; }
    }

    // Take text only from the safe Markdown DOM. Preserve TeX, not the flattened
    // MathML text (which would lose fraction and exponent boundaries).
    function plain(node) {
        if (node.nodeType === 3) return clean(node.nodeValue);
        if (node.nodeType !== 1 || node.localName === "button" ||
            node.classList.contains("code-toolbar")) return "";
        if (node.localName === "math") return clean(node.getAttribute("aria-label") || node.textContent);
        if (node.localName === "br") return "\n";
        const value = Array.from(node.childNodes, plain).join("");
        if (node.localName === "a") {
            const url = safeURL(node.getAttribute("href"));
            if (url && url !== value && !node.classList.contains("citation-link")) {
                return value + " (" + url + ")";
            }
        }
        return value;
    }

    function collect(title, message, markdown, doc) {
        if (!message || message.role !== "assistant" || message.incomplete ||
            typeof message.text !== "string" || !message.text.trim()) {
            throw new Error("Choose a completed answer to export.");
        }
        if (message.text.length > MAX_TEXT || message.text.split("\n").length > 4000) {
            throw new Error("This answer exceeds the export limit (64,000 characters or 4,000 lines).");
        }
        const sources = [], seen = new Set(), urls = new Set();
        let metadataLength = 0;
        const citations = Array.isArray(message.citations) ? message.citations : [];
        const web = Array.isArray(message.web_results) ? message.web_results : [];
        if (citations.length > MAX_SOURCES || web.length > MAX_SOURCES) {
            throw new Error("Source metadata exceeds the export limit.");
        }
        for (const [source, cited] of [...citations.map(value => [value, true]),
            ...web.map(value => [value, false])]) {
            if (!source || typeof source !== "object") continue;
            const url = safeURL(source.url);
            const label = clean(source.title || source.filename || "Source");
            const id = clean(source.source_id || "");
            const page = Number.isSafeInteger(source.page_number) && source.page_number > 0
                ? " · Page " + source.page_number : "";
            const date = source.retrieved_at ? "\nRetrieved: " + clean(source.retrieved_at) : "";
            const identity = JSON.stringify([id, url, label, page]);
            if (seen.has(identity) || (!cited && url && urls.has(url))) continue;
            seen.add(identity);
            if (url) urls.add(url);
            const record = (id ? "[" + id + "] " : "") + label + page + date + (url ? "\n" + url : "");
            metadataLength += record.length;
            if (sources.length >= MAX_SOURCES || metadataLength > MAX_METADATA) {
                throw new Error("Source metadata exceeds the export limit.");
            }
            sources.push(record);
        }
        const parsed = doc.createElement("div");
        markdown.render(parsed, message.text, citations);
        const blocks = [];
        for (const node of parsed.children) {
            const tag = node.localName;
            if (/^h[2-6]$/u.test(tag)) {
                blocks.push({kind: "heading", text: plain(node), font: "bold", size: tag === "h2" ? 17 : 14, gap: 10});
            } else if (tag === "ul" || tag === "ol") {
                let number = tag === "ol" ? node.start || 1 : 0;
                for (const item of node.children) {
                    blocks.push({kind: "list", text: (tag === "ol" ? number++ + ". " : "• ") + plain(item), indent: 12, gap: 4});
                }
            } else if (node.classList.contains("code-block")) {
                const code = node.querySelector("pre");
                blocks.push({kind: "code", text: clean(code?.textContent || ""), font: "mono", size: 9.5, indent: 10, gap: 10, code: true});
            } else if (node.classList.contains("table-scroll")) {
                const rows = Array.from(node.querySelectorAll("tr"), row =>
                    Array.from(row.children, cell => plain(cell)));
                if (rows.length) blocks.push({kind: "table", rows});
            } else if (tag === "hr") {
                blocks.push({kind: "rule", rule: true});
            } else if (tag === "blockquote") {
                for (const paragraph of node.children) {
                    blocks.push({kind: "quote", text: plain(paragraph), font: "italic", indent: 12, gap: 6});
                }
            } else {
                blocks.push({kind: "paragraph", text: plain(node), gap: 9});
            }
        }
        if (sources.length) {
            blocks.push({kind: "heading", text: "Sources", font: "bold", size: 17, gap: 10});
            sources.forEach(text => blocks.push({kind: "source", text, size: 9.5, gap: 8}));
        }
        const heading = clean(title || "Answer").slice(0, 100);
        return {heading, blocks};
    }

    return Object.freeze({clean, collect, filename});
})();
if (typeof module === "object" && module.exports) module.exports = NexusAnswerContent;
