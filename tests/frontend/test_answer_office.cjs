"use strict";

const assert = require("node:assert/strict");
const test = require("node:test");
const {create, filename} = require("../../src/nexusai/api/web/answer-office.js");
const markdown = require("../../src/nexusai/api/web/markdown.js");
const {documentFixture} = require("./helpers/answer_export_fixture.cjs");

const text = "# Machine learning\n\nLearn from **data**, including Hausa ɗan, 中文 and α.\n\n" +
    "1. Train\n2. Test\n\n| Model | Score | ID |\n| --- | ---: | --- |\n| SVM | 91 | 0012 |\n" +
    "| Tree | 88.5 | =SUM(1,2) |\n\n```python\nprint('hello')\n```\n\n$$\\frac{a}{b}$$";
const message = {role:"assistant", text, citations:[{source_id:"W1",title:"Verified source",url:"https://example.org/"}]};
const doc = documentFixture().doc;

function crc32(bytes) {
    let crc = 0xffffffff;
    for (const n of bytes) {
        crc ^= n;
        for (let j = 0; j < 8; j++) crc = (crc >>> 1) ^ (crc & 1 ? 0xedb88320 : 0);
    }
    return (crc ^ 0xffffffff) >>> 0;
}
async function archive(format, data = message) {
    const blob = create(format, "Research & results", data, markdown, doc);
    assert.match(blob.type, /application\/vnd.openxmlformats-officedocument/);
    const bytes = Buffer.from(await blob.arrayBuffer());
    const end = bytes.length - 22;
    assert.equal(bytes.readUInt32LE(end), 0x06054b50);
    const count = bytes.readUInt16LE(end + 10);
    const dir = bytes.readUInt32LE(end + 16);
    const files = new Map();
    let central = dir;
    for (let i = 0; i < count; i++) {
        assert.equal(bytes.readUInt32LE(central), 0x02014b50);
        const offset = bytes.readUInt32LE(central + 42);
        const nameSize = bytes.readUInt16LE(central + 28);
        const name = bytes.subarray(central + 46, central + 46 + nameSize).toString();
        const size = bytes.readUInt32LE(central + 24);
        assert.equal(bytes.readUInt32LE(offset), 0x04034b50);
        assert.equal(bytes.readUInt16LE(offset + 8), 0);
        const localLength = bytes.readUInt16LE(offset + 26);
        assert.equal(bytes.subarray(offset + 30, offset + 30 + localLength).toString(), name);
        const start = offset + 30 + localLength;
        const part = bytes.subarray(start, start + size);
        assert.equal(crc32(part), bytes.readUInt32LE(central + 16));
        assert.equal(crc32(part), bytes.readUInt32LE(offset + 14));
        files.set(name, part.toString());
        central += 46 + nameSize + bytes.readUInt16LE(central + 30) + bytes.readUInt16LE(central + 32);
    }
    assert.equal(central, end);
    assert.ok(files.has("[Content_Types].xml"));
    assert.ok(files.has("_rels/.rels"));
    for (const [name, data] of files) {
        assert.ok(!name.includes(".."));
        assert.doesNotMatch(data, /TargetMode="External"|vbaProject|<script[> ]|<w:instrText[> ]/u);
    }
    return files;
}

test("Word is a real OOXML package with editable paragraphs, table cells, Unicode and citations", async () => {
    const files = await archive("docx");
    const main = files.get("word/document.xml");
    assert.match(main, /<w:tbl>/);
    assert.match(main, /<w:t xml:space="preserve">0012<\/w:t>/);
    assert.match(main, /Machine learning/);
    assert.match(main, /Hausa ɗan, 中文 and α/);
    assert.match(main, /Research &amp; results/);
    assert.match(main, /Verified source/);
    assert.match(main, /https:\/\/example.org\//);
    assert.match(main, /\\frac\{a\}\{b\}/);
    assert.match(main, /print\(&apos;hello&apos;\)/);
    assert.ok(files.has("word/styles.xml"));
    assert.match(files.get("_rels/.rels"), /Target="word\/document.xml"/);
});

test("Excel places Markdown tables in editable worksheets and types only unambiguous numbers", async () => {
    const files = await archive("xlsx");
    assert.match(files.get("xl/workbook.xml"), /name="Answer".*name="Table 1"/);
    const answer = files.get("xl/worksheets/sheet1.xml");
    const sheet = files.get("xl/worksheets/sheet2.xml");
    assert.match(sheet, /r="B2" s="2" t="n"><v>91<\/v>/);
    assert.match(sheet, /r="B3" s="2" t="n"><v>88\.5<\/v>/);
    assert.match(sheet, /r="C2" s="2" t="inlineStr".*?0012/);
    assert.match(sheet, /r="C3" s="2" t="inlineStr".*?=SUM\(1,2\)/);
    assert.doesNotMatch(sheet, /<f(?:[\s>])/u);
    assert.match(answer,/Verified source/);
    assert.match(answer, /<pageSetUpPr fitToPage="1"\/>/);
    assert.match(sheet, /orientation="landscape" fitToWidth="1" fitToHeight="0"/);
    assert.match(answer,/Table 1 \(see worksheet\)/);
});

test("PowerPoint includes editable slide parts, layout and theme, and preserves every section", async () => {
    const files = await archive("pptx");
    const slides = [...files].filter(([name]) => /^ppt\/slides\/slide\d+\.xml$/u.test(name));
    assert.ok(slides.length >= 3);
    assert.ok(files.has("ppt/slideMasters/slideMaster1.xml"));
    assert.ok(files.has("ppt/slideLayouts/slideLayout1.xml"));
    assert.ok(files.has("ppt/theme/theme1.xml"));
    assert.match(files.get("ppt/presentation.xml"), /cx="12192000" cy="6858000"/);
    const contents = slides.map(([,data]) => data).join("\n");
    assert.match(contents,/Machine learning/);
    assert.match(contents,/Hausa ɗan, 中文 and α/);
    assert.match(contents,/Model: SVM \| Score: 91 \| ID: 0012/);
    assert.match(contents,/Verified source/);
    assert.match(contents,/print\(&apos;hello&apos;\)/);
    assert.match(contents,/\\frac\{a\}\{b\}/);
    assert.match(contents,/<p:sp>/);
    assert.doesNotMatch(contents, /<p:pic>/);
});

test("Office XML is escaped and spreadsheet formulas and OOXML-encoded text stay inert", async () => {
    const hostile = {role:"assistant",text:"<script>alert(1)</script>\n\n" +
        "| Text | Value |\n| --- | --- |\n| =HYPERLINK(\"https://example.com\") | `_x0041_` |\n" +
        "| @SUM(A1) | +cmd |\n\n```\n{\\rtf1} & <attack/>\n```"};
    for (const format of ["docx","xlsx","pptx"]) {
        const files = await archive(format, hostile);
        const data = [...files.values()].join("\n");
        assert.match(data,/&lt;script&gt;alert\(1\)&lt;\/script&gt;/);
        assert.doesNotMatch(data, /<f(?:[\s>])|<attack\/>|<script>|TargetMode="External"/);
        if (format === "xlsx") assert.match(data, /_x005F_x0041_/);
    }
});

test("CSV neutralizes formula prefixes, preserves quotes, Unicode and safe numeric values", async () => {
    const hostile = {role:"assistant",text:"| Field | Value |\n| --- | --- |\n| =SUM(1,2) | -12 |\n| +cmd | @SUM(A1) |\n| 0012 | \"ɗan\" |"};
    const blob = create("csv", "Test", hostile, markdown, doc);
    const bytes = Buffer.from(await blob.arrayBuffer());
    assert.equal(bytes.subarray(0,3).toString("hex"),"efbbbf");
    const value = bytes.toString();
    assert.ok(value.includes('"\'=SUM(1,2)","-12"'));
    assert.ok(value.includes('"\'+cmd","\'@SUM(A1)"'));
    assert.ok(value.includes('"0012","""ɗan"""'));
});

test("RTF escapes control syntax, TXT is plain Unicode, EML has fixed headers and MIME body only", async () => {
    const hostile = {role:"assistant",text:"```\n{\\object} ɗan\nBcc: stranger@example.org\n```"};
    const rtf = await create("rtf", "Test", hostile, markdown, doc).text();
    assert.ok(rtf.startsWith("{\\rtf1"));
    assert.ok(rtf.includes("\\{\\\\object\\}"));
    assert.ok(rtf.includes("\\u599?"));
    const txt = await create("txt", "Test", hostile, markdown, doc).text();
    assert.match(txt,/\{\\object\} ɗan/);
    const eml = await create("eml", "Injected\r\nTo: other@example.org", hostile, markdown, doc).text();
    const [headers, body] = eml.split("\r\n\r\n");
    assert.match(headers,/Subject: Nexumetria answer/);
    assert.match(headers,/X-Unsent: 1/);
    assert.doesNotMatch(headers,/\n(?:To|Bcc|Cc):|text\/html/);
    const decoded = Buffer.from(body.replace(/\s/gu,""),"base64").toString("utf8");
    assert.match(decoded,/Bcc: stranger@example.org/);
    assert.match(decoded,/ɗan/);
});

test("all export formats reject unsupported, incomplete, oversized messages and have bounded safe filenames", () => {
    for (const format of ["docx","xlsx","pptx","rtf","csv","txt","eml"]) {
        assert.equal(filename("../../Test?*",format),"Nexumetria-Test."+format);
        assert.throws(()=>create(format,"Test",{role:"user",text:"user"},markdown,doc),/completed answer/);
        assert.throws(()=>create(format,"Test",{role:"assistant",text:"Stopped",incomplete:true},markdown,doc),/completed answer/);
        assert.throws(()=>create(format,"Test",{role:"assistant",text:"x".repeat(64001)},markdown,doc),/export limit/);
    }
    assert.throws(()=>create("docm","Test",message,markdown,doc),/Unsupported/);
    assert.throws(()=>filename("Test","../../bad"),/Unsupported/);
    const tooMany = {role:"assistant",text:Array.from({length:33},()=> "| A | C |\n| --- | --- |\n| B | D |\n").join("\n")};
    assert.throws(()=>create("xlsx","Test",tooMany,markdown,doc),/32 tables/);
});

test("large PowerPoint content is split into bounded slides rather than silently clipped", async () => {
    const data = {role:"assistant",text:Array.from({length:30},(_,i)=>"Paragraph "+i+" "+ "word ".repeat(20)).join("\n\n")};
    const files = await archive("pptx",data);
    const slides = [...files].filter(([name])=>/^ppt\/slides\/slide\d+\.xml$/u.test(name));
    assert.ok(slides.length > 3);
    assert.ok(slides.some(([,xml])=>xml.includes("Paragraph 29")));
    assert.ok(slides.every(([,xml])=>(xml.match(/<p:sp>/gu)||[]).length<=14));
});
