"use strict";

const assert = require("node:assert/strict");
const test = require("node:test");
const {render} = require("../../src/nexusai/api/web/markdown.js");

// Lightweight DOM contract tests, with no packages, browser driver or API calls.
class Node {
    constructor(document, tag, text = "") {
        this.ownerDocument = document;
        this.tagName = tag;
        this.children = [];
        this.attributes = {};
        this._text = text;
    }
    append(...children) { this.children.push(...children); }
    replaceChildren(...children) { this.children = children; this._text = ""; }
    set textContent(text) { this._text = String(text); this.children = []; }
    get textContent() { return this._text + this.children.map(child => child.textContent).join(""); }
    setAttribute(name, value) { this.attributes[name] = String(value); }
}
const document = {
    createElement: tag => new Node(document, tag),
    createElementNS: (namespace, tag) => {
        assert.equal(namespace, "http://www.w3.org/1998/Math/MathML");
        return new Node(document, tag);
    },
    createTextNode: text => new Node(document, "#text", text)
};
function answer(source, citations) {
    const root = document.createElement("div");
    render(root, source, citations);
    return root;
}
function descendants(node, tag) {
    return (node.tagName === tag ? [node] : [])
        .concat(node.children.flatMap(child => descendants(child, tag)));
}

test("headings, lists, emphasis and inline code", () => {
    const root = answer("## Learning plan\n\n**Python** and *math*.\n\n1. Study `fit()`\n2. Practise\n\n- Test\n- ~~Skip~~");
    assert.equal(descendants(root, "h3")[0].textContent, "Learning plan");
    assert.equal(descendants(root, "strong")[0].textContent, "Python");
    assert.equal(descendants(root, "em")[0].textContent, "math");
    assert.equal(descendants(root, "code")[0].textContent, "fit()");
    assert.equal(descendants(root, "ol").length, 1);
    assert.equal(descendants(root, "ul").length, 1);
    assert.equal(descendants(root, "li").length, 4);
    assert.equal(descendants(root, "del")[0].textContent, "Skip");
});

test("tables retain data and numerical alignment", () => {
    const root = answer("| Model | Accuracy |\n| --- | ---: |\n| **SVM** | 91% |\n| Tree | 88% |");
    assert.equal(descendants(root, "table").length, 1);
    assert.equal(descendants(root, "th")[1].className, "align-right");
    assert.deepEqual(descendants(root, "td").map(node => node.textContent), ["SVM", "91%", "Tree", "88%"]);
});

test("fenced code keeps exact text and does not create links or markup", () => {
    const code = 'def hello():\n    return "<script>[W1]</script>"';
    const root = answer("```python\n" + code + "\n```", [
        {source_id: "W1", url: "https://example.org"}
    ]);
    assert.equal(descendants(root, "pre")[0].textContent, code);
    assert.equal(descendants(root, "button")[0].textContent, "Copy code");
    assert.equal(descendants(root, "script").length, 0);
    assert.equal(descendants(root, "a").length, 0);
    assert.ok(descendants(root, "span").some(node => node.className === "token-keyword"));
});

test("hostile HTML and unsafe links remain text", () => {
    const source = '<img src=x onerror=alert(1)> <script>alert(1)</script>\n\n'
        + '[bad](javascript:alert) [data](data:text/html,evil) ![pixel](https://example.org/tracker)';
    const root = answer(source);
    for (const tag of ["img", "script", "iframe", "a"]) {
        assert.equal(descendants(root, tag).length, 0);
    }
    assert.ok(root.textContent.includes("<script>alert(1)</script>"));
    assert.ok(root.textContent.includes("javascript:alert"));
});

test("citation links use verified provenance, not model-supplied overrides", () => {
    const root = answer("Evidence [W1], [W1](https://evil.example/) [S1] [W2].", [
        {source_id: "W1", url: "https://research.example/"},
        {source_id: "S1", filename: "report.pdf"},
        {source_id: "W2", url: "javascript:alert"}
    ]);
    const links = descendants(root, "a");
    assert.equal(links.length, 2);
    for (const node of links) {
        assert.equal(node.href, "https://research.example/");
        assert.equal(node.rel, "noopener noreferrer");
    }
    assert.ok(root.textContent.includes("[S1]"));
    assert.ok(root.textContent.includes("[W2]"));
});

test("web links, escaped characters and technical identifiers", () => {
    const root = answer("Visit [Example](https://example.org/path). my_variable_name and \\*literal\\*.");
    assert.equal(descendants(root, "a")[0].href, "https://example.org/path");
    assert.equal(descendants(root, "em").length, 0);
    assert.ok(root.textContent.includes("my_variable_name"));
    assert.ok(root.textContent.includes("*literal*"));
});

test("math creates native fraction and exponent nodes, unsupported TeX remains text", () => {
    const root = answer("Inline \\(x^2\\) then $y_1$.\n\n$$\\frac{a+b}{2}$$\n\n\\(\\unknown{value}\\)");
    assert.equal(descendants(root, "math").length, 3);
    assert.equal(descendants(root, "msup").length, 1);
    assert.equal(descendants(root, "msub").length, 1);
    assert.equal(descendants(root, "mfrac").length, 1);
    assert.ok(root.textContent.includes("\\unknown{value}"));
});

test("oversized and incomplete responses are retained without executing content", () => {
    const text = "<script>" + "x".repeat(64_001);
    const root = answer(text);
    assert.equal(root.textContent, text);
    assert.equal(descendants(root, "script").length, 0);
    assert.equal(answer("```python\nprint(1)").textContent.includes("print(1)"), true);
});

test("render clears previous output; model-supplied code is never executed", () => {
    const root = answer("**Old**");
    render(root, "New\n\n```javascript\nthrow new Error('not executed')\n```");
    assert.equal(descendants(root, "strong").length, 0);
    assert.ok(root.textContent.includes("throw new Error"));
});

test("copy code copies only the original code, not UI labels or markup", async () => {
    const previous = Object.getOwnPropertyDescriptor(globalThis, "navigator");
    const copied = [];
    Object.defineProperty(globalThis, "navigator", {
        configurable: true,
        value: {clipboard: {writeText: async value => copied.push(value)}}
    });
    try {
        const source = 'const text = "<b>not HTML</b>";';
        const root = answer("```javascript\n" + source + "\n```");
        const button = descendants(root, "button")[0];
        await button.onclick();
        assert.deepEqual(copied, [source]);
        assert.equal(button.textContent, "Copied");
    } finally {
        if (previous) Object.defineProperty(globalThis, "navigator", previous);
        else delete globalThis.navigator;
    }
});

test("headings preserve technical names and literal currency", () => {
    const root = answer("## C#\n\nCost: $5 and $10.\n\nA * B * C.");
    assert.equal(descendants(root, "h3")[0].textContent, "C#");
    assert.ok(root.textContent.includes("$5 and $10"));
    assert.ok(root.textContent.includes("A * B * C"));
    assert.equal(descendants(root, "math").length, 0);
});


test("regression equations render hats, Greek variables and indexed summations", () => {
    const root = answer(String.raw`$$\hat{y} = \beta_0 + \beta_1 x$$

$$\sum_{i=1}^{n}(y_i-\hat{y}_i)^2$$

Inline \(\hat{y}\), \(\bar{x}\), \(\vec{v}\).`);
    assert.equal(descendants(root, "math").length, 5);
    assert.equal(descendants(root, "mover").length, 5);
    assert.equal(descendants(root, "msubsup").length, 1);
    assert.equal(descendants(root, "msubsup")[0].children[0].textContent, "∑");
    assert.ok(descendants(root, "mi").some(node => node.textContent === "β"));
    assert.ok(root.textContent.includes("∑"));
    assert.ok(!root.textContent.includes("\\hat"));
});

test("MathML text and named operators remain literal and safe", () => {
    const root = answer(String.raw`$$\operatorname{MSE} = \frac{1}{n}\sum_{i=1}^n e_i^2$$

$$\text{<script>not code</script>}$$`);
    assert.equal(descendants(root, "math").length, 2);
    assert.ok(descendants(root, "mi").some(node => node.textContent === "MSE"));
    assert.equal(descendants(root, "mtext")[0].textContent, "<script>not code</script>");
    assert.equal(descendants(root, "script").length, 0);
});
