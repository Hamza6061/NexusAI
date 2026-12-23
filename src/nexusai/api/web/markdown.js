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
        leftarrow: "←", in: "∈", forall: "∀", exists: "∃", ldots: "…",
        top: "⊤", bot: "⊥", perp: "⊥", cdots: "⋯", vdots: "⋮", ddots: "⋱",
        mid: "∣", vert: "|", Vert: "‖", lvert: "|", rvert: "|",
        lVert: "‖", rVert: "‖", langle: "⟨", rangle: "⟩", lbrace: "{", rbrace: "}",
        lfloor: "⌊", rfloor: "⌋", lceil: "⌈", rceil: "⌉",
        notin: "∉", subset: "⊂", subseteq: "⊆", superset: "⊃", supset: "⊃",
        supseteq: "⊇", cup: "∪", cap: "∩", emptyset: "∅", varnothing: "∅",
        propto: "∝", sim: "∼", simeq: "≃", equiv: "≡", ll: "≪", gg: "≫",
        iff: "⟺", implies: "⟹", mapsto: "↦", longrightarrow: "⟶",
        Leftarrow: "⇐", Rightarrow: "⇒", Leftrightarrow: "⇔",
        zeta: "ζ", eta: "η", iota: "ι", kappa: "κ", nu: "ν", xi: "ξ",
        rho: "ρ", chi: "χ", psi: "ψ", upsilon: "υ", varepsilon: "ϵ",
        vartheta: "ϑ", varphi: "ϕ", varrho: "ϱ", varsigma: "ς",
        Theta: "Θ", Lambda: "Λ", Xi: "Ξ", Pi: "Π", Phi: "Φ", Psi: "Ψ",
        ell: "ℓ", hbar: "ℏ", Re: "ℜ", Im: "ℑ", aleph: "ℵ", circ: "∘",
        otimes: "⊗", oplus: "⊕", ast: "∗", bullet: "•", prime: "′",
        ddagger: "‡", dagger: "†", mp: "∓",
        bigcup: "⋃", bigcap: "⋂", oint: "∮", iint: "∬", iiint: "∭"
    });

    const SPACING = Object.freeze({
        quad: "1em", qquad: "2em", thinspace: "0.167em",
        medspace: "0.222em", thickspace: "0.278em", enspace: "0.5em",
        ",": "0.167em", ":": "0.222em", ";": "0.278em",
        "!": "-0.167em", " ": "0.333em"
    });
    const FONT_VARIANTS = Object.freeze({
        mathrm: "normal", mathbf: "bold", mathit: "italic", mathbb: "double-struck",
        mathcal: "script", mathscr: "script", mathfrak: "fraktur",
        mathsf: "sans-serif", mathtt: "monospace", boldsymbol: "bold-italic"
    });
    const MATRIX_FENCES = Object.freeze({
        matrix: ["", ""], pmatrix: ["(", ")"], bmatrix: ["[", "]"],
        Bmatrix: ["{", "}"], vmatrix: ["|", "|"], Vmatrix: ["‖", "‖"],
        cases: ["{", ""], aligned: ["", ""], gathered: ["", ""]
    });

    // Render a bounded scientific subset of TeX using native MathML. Unsupported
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
        const space = width => {
            const node = m("mspace");
            node.setAttribute("width", width);
            return node;
        };
        function delimiter(value) {
            const node = m("mo", value);
            node.setAttribute("stretchy", "true");
            return node;
        }
        function commandName() {
            const name = /^[A-Za-z]+/.exec(expression.slice(i))?.[0];
            if (name) {
                i += name.length;
                return name;
            }
            if (i >= expression.length) throw new Error("Missing command");
            return expression[i++];
        }
        function literalGroup() {
            skip();
            if (expression[i++] !== "{") throw new Error("Missing text group");
            const end = expression.indexOf("}", i);
            if (end < i || /[{}\\]/u.test(expression.slice(i, end))) {
                throw new Error("Unsupported text group");
            }
            const literal = expression.slice(i, end);
            i = end + 1;
            return literal;
        }
        function takeDelimiter() {
            skip();
            const character = expression[i++];
            if (character === ".") return space("0em");
            if (character === "\\") {
                const name = commandName();
                if (["{", "}", "|"].includes(name)) {
                    return delimiter(name === "|" ? "‖" : name);
                }
                if (["vert", "Vert", "lvert", "rvert", "lVert", "rVert",
                    "langle", "rangle", "lbrace", "rbrace", "lfloor", "rfloor",
                    "lceil", "rceil", "mid"].includes(name)) {
                    return delimiter(SYMBOLS[name]);
                }
                throw new Error("Unsupported delimiter");
            }
            if (character && "()[]|<>‖".includes(character)) return delimiter(character);
            throw new Error("Missing delimiter");
        }
        const atCellEnd = () => expression[i] === "&"
            || expression.startsWith("\\\\", i)
            || expression.startsWith("\\end{", i);
        function row(depth, grouped = false, cell = false) {
            if (depth > 15) throw new Error("Math nesting limit");
            const result = m("mrow");
            while (i < expression.length) {
                skip();
                if (i >= expression.length) break;
                if (cell && atCellEnd()) return result;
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
                if (/^\\(?:no)?limits(?![A-Za-z])/u.test(expression.slice(i))) {
                    i += expression.startsWith("\\nolimits", i) ? 9 : 7;
                    skip();
                }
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
        function environment(depth) {
            const name = literalGroup();
            if (!Object.hasOwn(MATRIX_FENCES, name)) throw new Error("Unsupported environment");
            const table = m("mtable");
            if (name === "aligned") table.setAttribute("columnalign", "right left");
            if (name === "cases") table.setAttribute("columnalign", "left left");
            let rows = 0;
            let expectedColumns = null;
            let finished = false;
            while (!finished) {
                if (++rows > 20) throw new Error("Too many matrix rows");
                const tr = m("mtr");
                let columns = 0;
                while (true) {
                    if (++columns > 20) throw new Error("Too many matrix columns");
                    const td = m("mtd");
                    td.append(row(depth + 1, false, true));
                    tr.append(td);
                    if (expression[i] === "&") {
                        i++;
                        continue;
                    }
                    if (expression.startsWith("\\\\", i)) {
                        i += 2;
                        skip();
                        // A final row separator is legal immediately before the end.
                        if (!expression.startsWith("\\end{", i)) break;
                    }
                    if (expression.startsWith("\\end{", i)) {
                        i += 4;
                        if (literalGroup() !== name) throw new Error("Mismatched environment");
                        finished = true;
                        break;
                    }
                    throw new Error("Unclosed environment");
                }
                if (name !== "aligned" && expectedColumns !== null && columns !== expectedColumns) {
                    throw new Error("Inconsistent matrix columns");
                }
                expectedColumns ??= columns;
                table.append(tr);
            }
            const [left, right] = MATRIX_FENCES[name];
            const result = m("mrow");
            if (left) result.append(delimiter(left));
            result.append(table);
            if (right) result.append(delimiter(right));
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
                const name = commandName();
                if (Object.hasOwn(SPACING, name)) return space(SPACING[name]);
                if (["{", "}", "%", "$", "#", "_", "&"].includes(name)) return m("mo", name);
                if (name === "|") return delimiter("‖");
                if (["left", "right", "middle", "big", "Big", "bigg", "Bigg",
                    "bigl", "bigr", "Bigl", "Bigr", "biggl", "biggr", "Biggl", "Biggr"].includes(name)) {
                    return takeDelimiter();
                }
                if (name === "begin") return environment(depth + 1);
                if (Object.hasOwn(FONT_VARIANTS, name)) {
                    const node = m("mstyle");
                    node.setAttribute("mathvariant", FONT_VARIANTS[name]);
                    const child = atom(depth + 1);
                    if (!child) throw new Error("Missing font argument");
                    node.append(child);
                    return node;
                }
                if (["displaystyle", "textstyle", "scriptstyle", "scriptscriptstyle"].includes(name)) return null;
                if (["frac", "dfrac", "tfrac", "sqrt", "binom", "dbinom", "tbinom"].includes(name)) {
                    let rootIndex = null;
                    skip();
                    if (name === "sqrt" && expression[i] === "[") {
                        i++;
                        // Root indices are restricted to a short, ordinary math group.
                        rootIndex = m("mrow");
                        while (expression[i] !== "]") {
                            skip();
                            if (expression[i] === "]") break;
                            if (i >= expression.length || rootIndex.children.length >= 30) {
                                throw new Error("Invalid root index");
                            }
                            const index = atom(depth + 1);
                            if (index) rootIndex.append(index);
                        }
                        i++;
                        if (!rootIndex.children.length) throw new Error("Empty root index");
                    }
                    const formula = m(name === "sqrt" ? (rootIndex ? "mroot" : "msqrt") : "mfrac");
                    const first = atom(depth + 1);
                    if (!first) throw new Error("Missing argument");
                    formula.append(first);
                    if (name !== "sqrt") {
                        const second = atom(depth + 1);
                        if (!second) throw new Error("Missing denominator");
                        formula.append(second);
                        if (name.endsWith("binom")) {
                            formula.setAttribute("linethickness", "0");
                            const wrapper = m("mrow");
                            wrapper.append(delimiter("("), formula, delimiter(")"));
                            return wrapper;
                        }
                    } else if (rootIndex) formula.append(rootIndex);
                    return formula;
                }
                if (name === "overset" || name === "underset" || name === "stackrel") {
                    const mark = atom(depth + 1);
                    const base = atom(depth + 1);
                    if (!mark || !base) throw new Error("Missing annotation argument");
                    const formula = m(name === "underset" ? "munder" : "mover");
                    formula.append(base, mark);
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
                    const literal = literalGroup();
                    const node = m(name === "text" ? "mtext" : "mi", literal);
                    if (name === "operatorname") node.setAttribute("mathvariant", "normal");
                    return node;
                }
                if (Object.hasOwn(SYMBOLS, name)) {
                    const symbol = SYMBOLS[name];
                    return m(/^\p{L}$/u.test(symbol) ? "mi" : "mo", symbol);
                }
                if (name === "pmod") {
                    const argument = atom(depth + 1);
                    if (!argument) throw new Error("Missing modulus");
                    const formula = m("mrow");
                    formula.append(space("0.5em"), delimiter("("), m("mi", "mod"),
                        space("0.167em"), argument, delimiter(")"));
                    return formula;
                }
                if (["sin", "cos", "tan", "cot", "sec", "csc", "arcsin", "arccos", "arctan",
                    "sinh", "cosh", "tanh", "log", "ln", "exp", "min", "max", "lim",
                    "arg", "argmin", "argmax", "sup", "inf", "det", "dim", "ker", "gcd",
                    "Pr", "mod", "bmod"].includes(name)) {
                    const node = m("mi", name === "bmod" ? "mod" : name);
                    node.setAttribute("mathvariant", "normal");
                    return node;
                }
                throw new Error("Unsupported command");
            }
            if (/[0-9]/u.test(c)) {
                const rest = /^[0-9.]*/u.exec(expression.slice(i))[0];
                i += rest.length;
                return m("mn", c + rest);
            }
            if (/\p{L}/u.test(c)) return m("mi", c);
            if (/[\p{Sm}]/u.test(c) || "+-=<>×÷−±≤≥≈∑∫∞.,:;()[]|!*/\'%°?".includes(c)) return m("mo", c);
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
