"use strict";

// Dependency-free browser-contract simulation. The optional canvas factory is
// used only by the separate local verification of real JPEG-encoded PDF pages.
function documentFixture(canvasFactory) {
    const painted = [];
    class Node {
        constructor(doc, tag, value = "") {
            this.ownerDocument = doc;
            this.localName = tag;
            this.nodeType = tag === "#text" ? 3 : 1;
            this.nodeValue = this.nodeType === 3 ? value : null;
            this.childNodes = [];
            this.className = "";
            this.attributes = new Map();
            this.classList = {contains: value => this.className.split(/\s+/).includes(value)};
        }
        get children() { return this.childNodes.filter(child => child.nodeType === 1); }
        get textContent() {
            return this.nodeType === 3 ? this.nodeValue : this.childNodes.map(child => child.textContent).join("");
        }
        set textContent(value) { this.childNodes = [new Node(this.ownerDocument, "#text", String(value))]; }
        append(...children) { this.childNodes.push(...children); }
        replaceChildren(...children) { this.childNodes = children; }
        getAttribute(name) { return this.attributes.get(name) || null; }
        setAttribute(name, value) { this.attributes.set(name, String(value)); }
        get href() { return this.getAttribute("href"); }
        set href(value) { this.setAttribute("href", value); }
        querySelectorAll(tag) {
            return this.children.flatMap(child =>
                (child.localName === tag ? [child] : []).concat(child.querySelectorAll(tag)));
        }
        querySelector(tag) { return this.querySelectorAll(tag)[0] || null; }
    }
    const doc = {
        createElement(tag) {
            if (tag !== "canvas") return new Node(doc, tag);
            if (canvasFactory) return canvasFactory();
            const ctx = {
                measureText(value) { return {width: Array.from(value).length * 6}; },
                scale() {}, fillRect() {},
                fillText(value) { painted.push(value); }
            };
            // The PDF contract tests use an inert image fixture; actual JPEG
            // decoding and rendering are verified separately with a PDF reader.
            return {getContext: () => ctx, toDataURL: () => "data:image/jpeg;base64,/9j/2Q=="};
        },
        createElementNS: (_, tag) => new Node(doc, tag),
        createTextNode: value => new Node(doc, "#text", value)
    };
    return {doc, painted};
}
module.exports = {documentFixture};
