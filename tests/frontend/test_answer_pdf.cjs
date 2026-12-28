"use strict";

const assert = require("node:assert/strict");
const test = require("node:test");
const {create, filename} = require("../../src/nexusai/api/web/answer-pdf.js");
const markdown = require("../../src/nexusai/api/web/markdown.js");

const {documentFixture} = require("./helpers/answer_export_fixture.cjs");

const answer = (text, extra = {}) => ({role: "assistant", text, ...extra});
async function output(text, extra = {}, title = "Machine learning") {
    const {doc, painted} = documentFixture();
    const blob = create(title, answer(text, extra), markdown, doc);
    assert.equal(blob.type, "application/pdf");
    const bytes = Buffer.from(await blob.arrayBuffer());
    const pdf = bytes.toString("latin1");
    return {pdf, bytes, painted};
}

function extracted(pdf) {
    return [...pdf.matchAll(/<([a-f0-9]+)> Tj/g)]
        .map(match => Buffer.from(match[1], "hex").toString("latin1")).join("\n");
}

test("real PDF structure has correct byte offsets and selectable Western text", async () => {
    const {pdf, bytes} = await output("# What is machine learning?\n\nA model learns from examples.");
    assert.match(pdf, /^%PDF-1\.4\n/);
    const start = Number(pdf.match(/startxref\n(\d+)\n%%EOF/)[1]);
    assert.equal(bytes.subarray(start, start + 4).toString(), "xref");
    const lines = pdf.slice(start).split("\n");
    const count = Number(lines[1].split(" ")[1]);
    for (let i = 1; i < count; i++) {
        const offset = Number(lines[i + 2].slice(0, 10));
        assert.equal(bytes.subarray(offset, offset + String(i).length + 6).toString(), i + " 0 obj");
    }
    assert.match(pdf, /\/MediaBox \[0 0 595 842\]/);
    assert.match(extracted(pdf), /What is machine learning\?/);
    assert.match(extracted(pdf), /A model learns from examples\./);
});

test("lists, code, Markdown links, tables, mathematics and sources retain meaningful text", async () => {
    const {pdf} = await output(
        "## Results\n\n1. Train\n2. Test\n\n| Model | Accuracy |\n| --- | ---: |\n| SVM | 91% |\n\n" +
        "```python\nprint('hello')\n```\n\n$$\\frac{a}{b}$$\n\nSee [Example](https://example.org/) [W1].",
        {citations: [{source_id: "W1", title: "Verified report", url: "https://research.example/"}],
            web_results: [{title: "Duplicate", url: "https://research.example/"}]}
    );
    const text = extracted(pdf);
    for (const fragment of ["Results", "1. Train", "2. Test", "Model", "Accuracy", "SVM", "91%",
        "print('hello')", "\\frac{a}{b}", "https://example.org/", "[W1] Verified report", "https://research.example/"]) {
        assert.ok(text.includes(fragment), fragment + " absent in " + text);
    }
    assert.doesNotMatch(text, /Copy code|Duplicate/);
});

test("untrusted text is hex encoded and cannot introduce PDF operators or actions", async () => {
    const malicious = ") /OpenAction << /S /JavaScript /JS (alert) >>\n\n<img src=x onerror=alert(1)> [bad](javascript:alert)";
    const {pdf} = await output(malicious, {citations: [
        {title: "Hostile source", url: "javascript:alert(123)"},
        {source_id: "W1", title: "First citation", url: "https://example.com/"},
        {source_id: "W2", title: "Second citation", url: "https://example.com/"}
    ]});
    assert.doesNotMatch(pdf, /\/OpenAction|\/JavaScript|onerror|javascript:|\/Annots/);
    const text = extracted(pdf);
    assert.ok(text.includes("/OpenAction"));
    assert.match(text, /onerror=alert/);
    assert.doesNotMatch(text, /javascript:alert\(123\)/);
    assert.match(text, /\[W1\] First citation/);
    assert.match(text, /\[W2\] Second citation/);
});

test("Unicode outside WinAnsi is rendered via local canvas rather than silently discarded", async () => {
    const {pdf, painted} = await output("English paragraph.\n\n日本語と数式 α²");
    assert.match(pdf, /\/Subtype \/Image/);
    assert.match(pdf, /\/Im0 Do/);
    assert.ok(painted.some(value => value.includes("日本語と数式 α²")));
    assert.match(pdf, /\/ActualText <feff65e5672c8a9e306865705f0f002003b100b2>/i);
    assert.match(extracted(pdf), /English paragraph/);
});

test("pagination, safe filename and explicit size limits", async () => {
    const {pdf} = await output(Array.from({length: 160}, (_, i) => "Paragraph " + i + ".").join("\n\n"));
    const count = Number(pdf.match(/\/Type \/Pages \/Count (\d+)/)[1]);
    assert.ok(count > 1);
    assert.match(extracted(pdf), /Paragraph 159/);
    assert.equal(filename("../../unsafe <script>"), "Nexumetria-unsafe-script.pdf");
    assert.equal(filename("日本語"), "Nexumetria-Answer.pdf");
    const {doc} = documentFixture();
    assert.throws(() => create("A", answer("x".repeat(64001)), markdown, doc), /export limit/);
    assert.throws(() => create("A", answer("Partial", {incomplete: "Stopped"}), markdown, doc), /completed answer/);
    assert.throws(() => create("A", answer("x\n".repeat(3999)), markdown, doc), /60-page/);
});
