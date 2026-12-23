"use strict";

// A deliberately bounded Markdown subset. Model output is untrusted text:
// never interpret it as HTML, CSS, executable code or remote image markup.
const NexusMarkdown = (() => {
    const MAX_LENGTH = 64_000;
    const MAX_LINES = 4_000;
    const MATH_NS = "http://www.w3.org/1998/Math/MathML";

    function make(parent, tag, text, className) {
        const node = parent.ownerDocument.createElement(tag);
        if (text !== undefined) node.textContent = text;
        if (className) node.className = className;
        parent.append(node);
        return node;
    }

    function safeLink(value) {
        if (typeof value !== "string" || value.length > 4096
            || /[\s\u0000-\u001f\u007f]/u.test(value)) return null;
        try {
            const url = new URL(value);
            if (!["https:", "http:"].includes(url.protocol)
                || !url.hostname || url.username || url.password) return null;
            return url.href;
        } catch {
            return null;
        }
    }

    function link(parent, label, url, className) {
        const anchor = make(parent, "a", label, className);
        anchor.href = url;
        anchor.target = "_blank";
        anchor.rel = "noopener noreferrer";
        anchor.title = url;
        return anchor;
    }

    const SYMBOLS = Object.freeze({
        alpha: "α", beta: "β", gamma: "γ", delta: "δ", epsilon: "ε",
        theta: "θ", lambda: "λ", mu: "μ", sigma: "σ", tau: "τ",
        phi: "φ", omega: "ω", pi: "π", Gamma: "Γ", Delta: "Δ",
        Sigma: "Σ", Omega: "Ω", infty: "∞", times: "×", cdot: "·",
        div: "÷", pm: "±", le: "≤", leq: "≤", ge: "≥", geq: "≥",
        ne: "≠", neq: "≠", approx: "≈", sum: "∑", prod: "∏",
        int: "∫", partial: "∂", nabla: "∇", to: "→", rightarrow: "→",
        leftarrow: "←", in: "∈", forall: "∀", exists: "∃", ldots: "…"
    });

    // Render a small, useful subset of TeX using native MathML. Unsupported
    // expressions stay visible as text rather than being silently changed.
    function math(parent, expression, display = false) {
        const fallback = () => make(parent, display ? "div" : "span",
            expression, display ? "math-block math-fallback" : "math-fallback");
        if (!expression.trim() || expression.length > 1500) {
            fallback();
            return;
        }
        const document = parent.ownerDocument;
        const m = (tag, value) => {
            const node = document.createElementNS(MATH_NS, tag);
            if (value !== undefined) node.textContent = value;
            return node;
        };
        let i = 0;
        let count = 0;
        const skip = () => {
            while (i < expression.length && /\s/u.test(expression[i])) i++;
        };
        function row(depth, grouped = false) {
            if (depth > 15) throw new Error("Math nesting limit");
            const result = m("mrow");
            while (i < expression.length) {
                skip();
                if (i >= expression.length) break;
                if (expression[i] === "}") {
                    if (!grouped) throw new Error("Unmatched brace");
                    i++;
                    return result;
                }
                let base = atom(depth);
                if (!base) continue;
                let sub = null;
                let sup = null;
                skip();
                while (expression[i] === "_" || expression[i] === "^") {
                    const op = expression[i++];
                    skip();
                    const index = atom(depth + 1);
                    if (!index) throw new Error("Missing index");
                    if (op === "_") {
                        if (sub) throw new Error("Repeated subscript");
                        sub = index;
                    } else {
                        if (sup) throw new Error("Repeated superscript");
                        sup = index;
                    }
                    skip();
                }
                if (sub || sup) {
                    const indexed = m(sub && sup ? "msubsup" : sub ? "msub" : "msup");
                    indexed.append(base);
                    if (sub) indexed.append(sub);
                    if (sup) indexed.append(sup);
                    base = indexed;
                }
                result.append(base);
            }
            if (grouped) throw new Error("Unclosed brace");
            return result;
        }
        function atom(depth) {
            if (depth > 15 || ++count > 1000) throw new Error("Math limit");
            skip();
            const c = expression[i++];
            if (c === undefined || c === "}" || c === "^" || c === "_") {
                throw new Error("Invalid math token");
            }
            if (c === "{") return row(depth + 1, true);
            if (c === "\\") {
                const name = /^[A-Za-z]+/.exec(expression.slice(i))?.[0];
                if (!name) throw new Error("Unsupported command");
                i += name.length;
                if (name === "left" || name === "right") return null;
                if (name === "frac" || name === "sqrt") {
                    const formula = m(name === "frac" ? "mfrac" : "msqrt");
                    const first = atom(depth + 1);
                    if (!first) throw new Error("Missing argument");
                    formula.append(first);
                    if (name === "frac") {
                        const second = atom(depth + 1);
                        if (!second) throw new Error("Missing denominator");
                        formula.append(second);
                    }
                    return formula;
                }
                const accents = {
                    hat: "ˆ", widehat: "ˆ", bar: "¯", overline: "¯",
                    vec: "→", tilde: "˜", widetilde: "˜", dot: "˙",
                    ddot: "¨", underline: "_"
                };
                if (Object.hasOwn(accents, name)) {
                    const base = atom(depth + 1);
                    if (!base) throw new Error("Missing accent argument");
                    const under = name === "underline";
                    const decorated = m(under ? "munder" : "mover");
                    decorated.setAttribute(under ? "accentunder" : "accent", "true");
                    const mark = m("mo", accents[name]);
                    mark.setAttribute("stretchy",
                        ["widehat", "widetilde", "overline", "underline", "vec"].includes(name)
                            ? "true" : "false");
                    decorated.append(base, mark);
                    return decorated;
                }
                // Text and named operators are literal MathML text, never HTML.
                if (name === "text" || name === "operatorname") {
                    skip();
                    if (expression[i++] !== "{") throw new Error("Missing text group");
                    const end = expression.indexOf("}", i);
                    if (end < i || /[{}\\]/u.test(expression.slice(i, end))) {
                        throw new Error("Unsupported text group");
                    }
                    const literal = expression.slice(i, end);
                    i = end + 1;
                    return m(name === "text" ? "mtext" : "mi", literal);
                }
                if (Object.hasOwn(SYMBOLS, name)) {
                    const symbol = SYMBOLS[name];
                    return m(/^\p{L}$/u.test(symbol) ? "mi" : "mo", symbol);
                }
                if (["sin", "cos", "tan", "log", "ln", "exp", "min", "max", "lim"].includes(name)) {
                    return m("mi", name);
                }
                throw new Error("Unsupported command");
            }
            if (/[0-9]/u.test(c)) {
                const rest = /^[0-9.]*/u.exec(expression.slice(i))[0];
                i += rest.length;
                return m("mn", c + rest);
            }
            if (/\p{L}/u.test(c)) return m("mi", c);
            if ("+-=<>×÷−±≤≥≈∑∫∞.,:;()[]|!".includes(c)) return m("mo", c);
            throw new Error("Unsupported math character");
        }

        try {
            const node = m("math");
            if (display) node.setAttribute("display", "block");
            node.setAttribute("aria-label", expression);
            node.append(row(0));
            if (i !== expression.length) throw new Error("Incomplete math");
            if (display) {
                const wrapper = make(parent, "div", undefined, "math-block");
                wrapper.append(node);
            } else {
                parent.append(node);
            }
        } catch {
            fallback();
        }
    }

    function inline(parent, value, citations, depth = 0) {
        if (depth > 5 || value.length > 8000) {
            parent.append(parent.ownerDocument.createTextNode(value));
            return;
        }
        // Each token is bounded by a single line and a limited match length.
        // Explicit inline math requires \\(...\\) or a non-currency $...$ span.
        const pattern = /\\([\\*`~_\[\]$|])|`([^`\n]{1,2000})`|\\\(([^\n]{1,1500}?)\\\)|\$([A-Za-z\\(][^$\n]{0,1499})\$|\[([^\]\n]{1,300})\]\(([^()\s]{1,2048})\)|\[([SW][1-9][0-9]{0,8})\]|(\*\*|__)(?!\s)([^\n]{1,2000}?)(?<!\s)\8|(~~)(?!\s)([^\n]{1,2000}?)(?<!\s)\10|(\*|_)(?!\s)([^\n]{1,2000}?)(?<!\s)\12/gu;
        let end = 0;
        const text = content => {
            if (content) parent.append(parent.ownerDocument.createTextNode(content));
        };
        for (const match of value.matchAll(pattern)) {
            text(value.slice(end, match.index));
            end = match.index + match[0].length;
            if (match[1] !== undefined) text(match[1]);
            else if (match[2] !== undefined) make(parent, "code", match[2], "inline-code");
            else if (match[3] !== undefined || match[4] !== undefined) {
                math(parent, match[3] ?? match[4]);
            } else if (match[5] !== undefined) {
                const url = safeLink(match[6]);
                // No image syntax is interpreted: ![...](...) stays non-embedded.
                const citationLabel = /^[SW][1-9][0-9]{0,8}$/u.test(match[5]);
                if (citationLabel) {
                    const verified = citations.find(item => item && item.source_id === match[5]);
                    const verifiedURL = verified ? safeLink(verified.url) : null;
                    const label = "[" + match[5] + "]";
                    if (verifiedURL) link(parent, label, verifiedURL, "citation-link");
                    else text(label);
                } else if (url && value[match.index - 1] !== "!") {
                    link(parent, match[5], url, "markdown-link");
                } else text(match[0]);
            } else if (match[7] !== undefined) {
                const source = citations.find(item => item && item.source_id === match[7]);
                const url = source ? safeLink(source.url) : null;
                if (url) link(parent, match[0], url, "citation-link");
                else if (source) make(parent, "span", match[0], "citation-label");
                else text(match[0]);
            } else {
                const delimiter = match[8] ?? match[10] ?? match[12];
                if (delimiter.startsWith("_") &&
                    (/\w/u.test(value[match.index - 1] || "")
                        || /\w/u.test(value[end] || ""))) {
                    text(match[0]);
                    continue;
                }
                const tag = match[8] ? "strong" : match[10] ? "del" : "em";
                const nested = match[9] ?? match[11] ?? match[13];
                inline(make(parent, tag), nested, citations, depth + 1);
            }
        }
        text(value.slice(end));
    }

    const LANGUAGE_NAMES = Object.freeze({
        py: "Python", python: "Python", js: "JavaScript", javascript: "JavaScript",
        ts: "TypeScript", typescript: "TypeScript", java: "Java", sql: "SQL",
        json: "JSON", bash: "Bash", sh: "Shell", zsh: "Zsh", html: "HTML",
        css: "CSS", text: "Plain text", txt: "Plain text"
    });
    const KEYWORDS = {
        python: new Set("and as assert async await break class continue def del elif else except False finally for from global if import in is lambda None nonlocal not or pass raise return True try while with yield".split(" ")),
        javascript: new Set("async await break case catch class const continue default delete do else export extends false finally for function if import in instanceof let new null of return static super switch this throw true try typeof undefined var void while yield".split(" ")),
        java: new Set("abstract boolean break byte case catch char class continue default do double else enum extends final finally float for if implements import int interface long new null package private protected public return short static super switch this throw throws true false try void while".split(" ")),
        sql: new Set("select from where join left right inner outer on group by order having asc desc limit insert into values update set delete create table drop alter union distinct as null is not and or count sum avg min max".split(" ")),
        json: new Set(["true", "false", "null"]),
        shell: new Set("if then else elif fi for while do done case esac function export return exit in".split(" "))
    };
    function highlight(code, text, language) {
        const key = ({py: "python", js: "javascript", ts: "javascript",
            typescript: "javascript", bash: "shell", sh: "shell", zsh: "shell"})[language] || language;
        const keywords = Object.hasOwn(KEYWORDS, key) ? KEYWORDS[key] : null;
        if (!keywords || text.length > 16_000) {
            code.textContent = text;
            return;
        }
        const pattern = /"(?:\\[^\n]|[^"\\\n])*"|'(?:\\[^\n]|[^'\\\n])*'|#[^\n]*|\/\/[^\n]*|--[^\n]*|\b\d+(?:\.\d+)?\b|\b[A-Za-z_$][\w$]*\b/gu;
        let end = 0;
        for (const token of text.matchAll(pattern)) {
            code.append(code.ownerDocument.createTextNode(text.slice(end, token.index)));
            const value = token[0];
            end = token.index + value.length;
            let kind = "";
            if (/^["']/u.test(value)) kind = "string";
            else if ((value.startsWith("#") && ["python", "shell"].includes(key))
                || (value.startsWith("//") && ["javascript", "java"].includes(key))
                || (value.startsWith("--") && key === "sql")) kind = "comment";
            else if (/^\d/u.test(value)) kind = "number";
            else if (keywords.has(key === "sql" ? value.toLowerCase() : value)) kind = "keyword";
            if (kind) make(code, "span", value, "token-" + kind);
            else code.append(code.ownerDocument.createTextNode(value));
        }
        code.append(code.ownerDocument.createTextNode(text.slice(end)));
    }

    function codeBlock(parent, language, text) {
        const block = make(parent, "div", undefined, "code-block");
        const toolbar = make(block, "div", undefined, "code-toolbar");
        const lang = language.toLowerCase();
        const name = Object.hasOwn(LANGUAGE_NAMES, lang) ? LANGUAGE_NAMES[lang] : (lang || "Code");
        make(toolbar, "span", name, "code-language");
        const copy = make(toolbar, "button", "Copy code", "copy-code");
        copy.type = "button";
        copy.onclick = async () => {
            try {
                await navigator.clipboard.writeText(text);
                copy.textContent = "Copied";
            } catch {
                copy.textContent = "Copy unavailable";
            }
        };
        const pre = make(block, "pre");
        const code = make(pre, "code");
        highlight(code, text, lang);
    }

    function tableCells(line) {
        if (!line.includes("|")) return null;
        let cells = [];
        let part = "";
        let code = false;
        const input = line.trim();
        for (let i = 0; i < input.length; i++) {
            const c = input[i];
            if (c === "\\" && input[i + 1] === "|") {
                part += "\\|";
                i++;
            } else if (c === "`") {
                code = !code;
                part += c;
            } else if (c === "|" && !code) {
                cells.push(part.trim());
                part = "";
            } else part += c;
        }
        cells.push(part.trim());
        if (input.startsWith("|")) cells.shift();
        if (input.endsWith("|") && cells[cells.length - 1] === "") cells.pop();
        return cells.length > 1 && cells.length <= 30 ? cells : null;
    }

    function tableHeader(lines, i) {
        const headers = tableCells(lines[i]);
        const separators = i + 1 < lines.length ? tableCells(lines[i + 1]) : null;
        return headers && separators && headers.length === separators.length
            && separators.every(cell => /^:?-{3,}:?$/u.test(cell))
            ? [headers, separators] : null;
    }

    const fence = line => /^ {0,3}(`{3,}|~{3,})\s*([a-zA-Z0-9_+.-]{0,32})\s*$/u.exec(line);
    const heading = line => /^ {0,3}(#{1,6})\s+(.+?)(?:\s+#+)?\s*$/u.exec(line);
    const listItem = line => /^ {0,3}([-+*]|\d{1,9}[.)])\s+(.+)$/u.exec(line);
    const horizontal = line => /^ {0,3}([-*_])(?:\s*\1){2,}\s*$/u.test(line);
    const mathStart = line => /^\s*(\$\$|\\\[)\s*(.*)$/u.exec(line);

    function render(parent, source, citations = []) {
        const value = typeof source === "string" ? source : "";
        parent.replaceChildren();
        const lines = value.replace(/\r\n?/gu, "\n").split("\n");
        const sources = Array.isArray(citations) ? citations.slice(0, 100) : [];
        if (value.length > MAX_LENGTH || lines.length > MAX_LINES) {
            make(parent, "div", value, "markdown-plain");
            return;
        }
        let i = 0;
        function special(index) {
            const current = lines[index];
            return !current.trim() || fence(current) || heading(current)
                || listItem(current) || horizontal(current) || mathStart(current)
                || /^\s*>/u.test(current) || tableHeader(lines, index);
        }
        while (i < lines.length) {
            const line = lines[i];
            if (!line.trim()) { i++; continue; }
            const code = fence(line);
            if (code) {
                const contents = [];
                const marker = code[1];
                i++;
                while (i < lines.length) {
                    const closing = lines[i].trim();
                    if (closing.length >= marker.length && [...closing].every(c => c === marker[0])) {
                        i++;
                        break;
                    }
                    contents.push(lines[i++]);
                }
                codeBlock(parent, code[2], contents.join("\n"));
                continue;
            }
            const title = heading(line);
            if (title) {
                inline(make(parent, "h" + Math.min(title[1].length + 1, 6)), title[2], sources);
                i++;
                continue;
            }
            if (horizontal(line)) {
                make(parent, "hr");
                i++;
                continue;
            }
            const formula = mathStart(line);
            if (formula) {
                const close = formula[1] === "$$" ? "$$" : "\\]";
                const pieces = [formula[2]];
                let closed = pieces[0].trimEnd().endsWith(close);
                i++;
                while (!closed && i < lines.length) {
                    pieces.push(lines[i++]);
                    closed = pieces[pieces.length - 1].trimEnd().endsWith(close);
                }
                if (closed) {
                    const last = pieces.length - 1;
                    pieces[last] = pieces[last].trimEnd().slice(0, -close.length);
                    math(parent, pieces.join("\n").trim(), true);
                } else make(parent, "p", formula[1] + pieces.join("\n"), "markdown-plain");
                continue;
            }
            const table = tableHeader(lines, i);
            if (table) {
                const [headers, separators] = table;
                const wrapper = make(parent, "div", undefined, "table-scroll");
                const view = make(wrapper, "table", undefined, "markdown-table");
                const header = make(make(view, "thead"), "tr");
                const body = make(view, "tbody");
                const alignments = separators.map(cell => cell.endsWith(":")
                    ? (cell.startsWith(":") ? "align-center" : "align-right") : "align-left");
                headers.forEach((cell, j) => {
                    const th = make(header, "th", undefined, alignments[j]);
                    th.scope = "col";
                    inline(th, cell, sources);
                });
                i += 2;
                while (i < lines.length) {
                    const cells = tableCells(lines[i]);
                    if (!cells || cells.length !== headers.length || fence(lines[i])) break;
                    const tr = make(body, "tr");
                    cells.forEach((cell, j) => inline(make(tr, "td", undefined, alignments[j]), cell, sources));
                    i++;
                }
                continue;
            }
            const item = listItem(line);
            if (item) {
                const ordered = /^\d/u.test(item[1]);
                const list = make(parent, ordered ? "ol" : "ul");
                if (ordered) list.start = Number.parseInt(item[1], 10);
                while (i < lines.length) {
                    const next = listItem(lines[i]);
                    if (!next || /^\d/u.test(next[1]) !== ordered || horizontal(lines[i])) break;
                    inline(make(list, "li"), next[2], sources);
                    i++;
                }
                continue;
            }
            if (/^\s*>/u.test(line)) {
                const block = make(parent, "blockquote");
                while (i < lines.length && /^\s*>/u.test(lines[i])) {
                    inline(make(block, "p"), lines[i++].replace(/^\s*>\s?/u, ""), sources);
                }
                continue;
            }
            const paragraph = [line.trim()];
            i++;
            while (i < lines.length && !special(i)) paragraph.push(lines[i++].trim());
            inline(make(parent, "p"), paragraph.join("\n"), sources);
        }
    }

    return Object.freeze({render});
})();

if (typeof module === "object" && module.exports) module.exports = NexusMarkdown;
