"use strict";

// A local, bounded A4 PDF writer. Model text never becomes PDF instructions.
// Standard PDF fonts keep Western text selectable; other glyphs are drawn using
// the browser's fonts. No remote images, embedded scripts or PDF actions.
const NexusAnswerPDF = (() => {
    const WIDTH = 595, HEIGHT = 842, MARGIN = 48, BOTTOM = 780;
    const MAX_PAGES = 60, MAX_BYTES = 24 * 1024 * 1024;
    const FONT = {regular: "F1", bold: "F2", mono: "F3", italic: "F4"};
    const SANS = 'Arial, "Liberation Sans", "Noto Sans", "DejaVu Sans", "PingFang SC", "Hiragino Sans", "Noto Sans CJK SC", sans-serif';
    const FAMILY = {regular: SANS, bold: SANS, italic: SANS,
        mono: '"Courier New", "Liberation Mono", "DejaVu Sans Mono", "Noto Sans Mono CJK SC", monospace'};
    const SPECIAL = new Map(Array.from("€‚ƒ„…†‡ˆ‰Š‹ŒŽ‘’“”•–—˜™š›œžŸ").map(
        (c, i) => [c, [128,130,131,132,133,134,135,136,137,138,139,140,142,145,
            146,147,148,149,150,151,152,153,154,155,156,158,159][i]]
    ));
    const encoder = new TextEncoder();
    const content = typeof module === "object" && module.exports
        ? require("./answer-content.js") : NexusAnswerContent;
    const {clean, collect} = content;
    const filename = title => content.filename(title, "pdf");

    function hexText(value) {
        let result = "";
        for (const c of value) {
            const cp = c.codePointAt(0);
            const byte = (cp >= 32 && cp <= 126 || cp >= 160 && cp <= 255) ? cp : SPECIAL.get(c);
            if (byte === undefined) return null;
            result += byte.toString(16).padStart(2, "0");
        }
        return result;
    }

    function unicodeHex(value) {
        let result = "feff";
        for (let i = 0; i < value.length; i++) result += value.charCodeAt(i).toString(16).padStart(4, "0");
        return result;
    }

    function canvasFont(font, size) {
        return (font === "bold" ? "bold " : font === "italic" ? "italic " : "") +
            size + "px " + FAMILY[font];
    }

    function wrap(value, width, measure, code) {
        const result = [];
        const chunks = clean(value).split("\n");
        for (const chunk of chunks) {
            const text = code ? chunk : chunk.replace(/\s+/gu, " ").trim();
            let line = "";
            for (const token of text.match(/\S+\s*|\s+/gu) || []) {
                if (measure(line + token) <= width) { line += token; continue; }
                if (line) {
                    result.push(code ? line : line.trimEnd());
                    line = "";
                }
                const word = code ? token : token.trimStart();
                if (measure(word) <= width) { line = word; continue; }
                // Bound even long unbroken URLs, code lines and Unicode words.
                const units = typeof Intl.Segmenter === "function"
                    ? Array.from(new Intl.Segmenter(undefined, {granularity: "grapheme"}).segment(word), x => x.segment)
                    : Array.from(word);
                for (const c of units) {
                    if (line && measure(line + c) > width) {
                        result.push(line);
                        line = "";
                    }
                    line += c;
                }
            }
            result.push(code ? line : line.trimEnd());
        }
        return result;
    }

    function layout(heading, blocks, measureContext) {
        const pages = [];
        let page, y;
        const width = WIDTH - 2 * MARGIN;
        const textLine = (text, x, baseline, font, size) =>
            page.push({text, x, y: baseline, font, size});
        function next() {
            if (pages.length >= MAX_PAGES) throw new Error("This answer exceeds the 60-page PDF limit.");
            page = [];
            pages.push(page);
            textLine("Nexumetria", MARGIN, 34, "bold", 10);
            textLine("Page " + pages.length, WIDTH - MARGIN - 44, 814, "regular", 9);
            y = 62;
        }
        function measure(font, size) {
            measureContext.font = canvasFont(font, size);
            return text => measureContext.measureText(text).width;
        }
        function ensure(height) { if (y + height > BOTTOM) next(); }
        function block(item) {
            const font = item.font || "regular";
            const size = item.size || 11.5;
            const indent = item.indent || 0;
            const lineHeight = size * 1.42;
            const lines = wrap(item.text, width - indent - 4, measure(font, size), item.code);
            // Keep headings near the next line of content whenever possible.
            if (font === "bold") ensure(lineHeight * 2 + (item.gap || 0));
            for (const line of lines) {
                ensure(lineHeight);
                textLine(line, MARGIN + indent, y + size, font, size);
                y += lineHeight;
            }
            y += item.gap || 0;
        }
        function table(rows) {
            const columns = rows[0].length;
            if (columns < 1 || columns > 6) {
                // Wide tables remain readable as labelled rows instead of clipping.
                rows.slice(1).forEach((row, i) => {
                    block({text: "Row " + (i + 1), font: "bold", gap: 3});
                    row.forEach((cell, j) => block({text: rows[0][j] + ": " + cell, indent: 10, gap: 3}));
                });
                if (rows.length === 1) block({text: rows[0].join(" | "), font: "bold", gap: 8});
                return;
            }
            const cellWidth = width / columns, size = 9.5, lineHeight = 13.5;
            rows.forEach((row, i) => {
                const font = i === 0 ? "bold" : "regular";
                const lines = row.map(cell => wrap(cell, cellWidth - 12, measure(font, size), false));
                const count = Math.max(...lines.map(cell => cell.length));
                for (let j = 0; j < count; j++) {
                    ensure(lineHeight + 2);
                    lines.forEach((cell, k) => {
                        if (j < cell.length) textLine(cell[j], MARGIN + k * cellWidth + 4, y + size, font, size);
                    });
                    y += lineHeight;
                }
                page.push({rule: true, y: y + 2});
                y += 7;
            });
            y += 8;
        }
        next();
        block({text: heading, font: "bold", size: 20, gap: 20});
        for (const item of blocks) {
            if (item.rows) table(item.rows);
            else if (item.rule) {
                ensure(14);
                page.push({rule: true, y: y + 4});
                y += 14;
            } else block(item);
        }
        return pages;
    }

    function pdf(pages, doc) {
        // Each non-ASCII raster page contains only lines outside WinAnsi.
        // The remaining lines are ordinary selectable PDF text on top.
        const objects = [null, null];
        const add = value => (objects.push(value), objects.length);
        const fontIds = ["Helvetica", "Helvetica-Bold", "Courier", "Helvetica-Oblique"].map(name =>
            add("<< /Type /Font /Subtype /Type1 /BaseFont /" + name + " /Encoding /WinAnsiEncoding >>"));
        const pageIds = [];
        let rasterBytes = 0;
        for (const page of pages) {
            const unsupported = page.filter(item => item.text && hexText(item.text) === null);
            let image = null;
            if (unsupported.length) {
                const canvas = doc.createElement("canvas");
                canvas.width = WIDTH * 2;
                canvas.height = HEIGHT * 2;
                const ctx = canvas.getContext("2d");
                if (!ctx) throw new Error("Unicode rendering is unavailable in this browser.");
                ctx.scale(2, 2);
                ctx.fillStyle = "#ffffff";
                ctx.fillRect(0, 0, WIDTH, HEIGHT);
                ctx.fillStyle = "#17221e";
                for (const item of unsupported) {
                    ctx.font = canvasFont(item.font, item.size);
                    ctx.textAlign = "left";
                    ctx.textBaseline = "alphabetic";
                    ctx.fillText(item.text, item.x, item.y);
                }
                const value = canvas.toDataURL("image/jpeg", 0.9);
                const prefix = "data:image/jpeg;base64,";
                if (!value.startsWith(prefix)) throw new Error("Unicode rendering failed.");
                const bytes = Uint8Array.from(atob(value.slice(prefix.length)), c => c.charCodeAt(0));
                rasterBytes += bytes.length;
                if (rasterBytes > MAX_BYTES) throw new Error("PDF exceeds the 24 MiB export limit.");
                image = add({head: "<< /Type /XObject /Subtype /Image /Width " + canvas.width +
                    " /Height " + canvas.height + " /ColorSpace /DeviceRGB /BitsPerComponent 8" +
                    " /Filter /DCTDecode /Length " + bytes.length + " >>", bytes});
                canvas.width = canvas.height = 1;
            }
            const commands = image ? ["q 595 0 0 842 0 0 cm /Im0 Do Q"] : [];
            for (const item of page) {
                if (item.rule) {
                    const y = (HEIGHT - item.y).toFixed(2);
                    commands.push("0.75 0.80 0.78 RG 0.5 w 48 " + y + " m 547 " + y + " l S");
                    continue;
                }
                const hex = hexText(item.text);
                if (hex === null) {
                    // Keep the original Unicode text available to PDF readers
                    // supporting ActualText, even if local fonts lack a glyph.
                    commands.push("/Span << /ActualText <" + unicodeHex(item.text) +
                        "> >> BDC BT /F1 " + item.size + " Tf 3 Tr 1 0 0 1 " +
                        item.x.toFixed(2) + " " + (HEIGHT - item.y).toFixed(2) +
                        " Tm <20> Tj 0 Tr ET EMC");
                    continue;
                }
                if (!hex) continue;
                commands.push("BT /" + FONT[item.font] + " " + item.size +
                    " Tf 0.09 0.13 0.12 rg 1 0 0 1 " + item.x.toFixed(2) + " " +
                    (HEIGHT - item.y).toFixed(2) + " Tm <" + hex + "> Tj ET");
            }
            const bytes = encoder.encode(commands.join("\n"));
            const content = add({head: "<< /Length " + bytes.length + " >>", bytes});
            const fonts = fontIds.map((id, i) => "/F" + (i + 1) + " " + id + " 0 R").join(" ");
            const xid = image ? " /XObject << /Im0 " + image + " 0 R >>" : "";
            pageIds.push(add("<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842]" +
                " /Resources << /Font << " + fonts + " >>" + xid + " >>" +
                " /Contents " + content + " 0 R >>"));
        }
        objects[0] = "<< /Type /Catalog /Pages 2 0 R >>";
        objects[1] = "<< /Type /Pages /Count " + pageIds.length + " /Kids [" +
            pageIds.map(id => id + " 0 R").join(" ") + "] >>";
        const chunks = [], offsets = [0];
        let length = 0;
        function emit(value) {
            const chunk = typeof value === "string" ? encoder.encode(value) : value;
            length += chunk.length;
            if (length > MAX_BYTES) throw new Error("PDF exceeds the 24 MiB export limit.");
            chunks.push(chunk);
        }
        emit("%PDF-1.4\n");
        emit(new Uint8Array([37, 226, 227, 207, 211, 10]));
        objects.forEach((value, i) => {
            offsets.push(length);
            emit((i + 1) + " 0 obj\n");
            if (typeof value === "string") emit(value);
            else {
                emit(value.head + "\nstream\n");
                emit(value.bytes);
                emit("\nendstream");
            }
            emit("\nendobj\n");
        });
        const xref = length;
        emit("xref\n0 " + offsets.length + "\n0000000000 65535 f \n");
        for (const offset of offsets.slice(1)) emit(String(offset).padStart(10, "0") + " 00000 n \n");
        emit("trailer\n<< /Size " + offsets.length + " /Root 1 0 R >>\nstartxref\n" + xref + "\n%%EOF\n");
        return new Blob(chunks, {type: "application/pdf"});
    }

    function create(title, message, markdown, doc = document) {
        const {heading, blocks} = collect(title, message, markdown, doc);
        const context = doc.createElement("canvas").getContext("2d");
        if (!context) throw new Error("PDF rendering is unavailable in this browser.");
        return pdf(layout(heading, blocks, context), doc);
    }

    return Object.freeze({create, filename});
})();
if (typeof module === "object" && module.exports) module.exports = NexusAnswerPDF;
