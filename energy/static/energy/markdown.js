(() => {
    const latexSymbols = {
        Rightarrow: "⇒",
        Leftarrow: "⇐",
        leftrightarrow: "↔",
        rightarrow: "→",
        leftarrow: "←",
        to: "→",
        leq: "≤",
        geq: "≥",
        neq: "≠",
        times: "×",
        cdot: "·",
        approx: "≈",
        Delta: "Δ",
        alpha: "α",
        beta: "β",
        gamma: "γ",
        theta: "θ",
        mu: "μ",
        pi: "π",
        pm: "±",
        sigma: "σ",
        omega: "ω",
        Omega: "Ω",
        "%": "%",
    };

    function replaceLatexSymbols(value) {
        return value.replace(
            /\\(Rightarrow|Leftarrow|leftrightarrow|rightarrow|leftarrow|leq|geq|neq|times|cdot|approx|Delta|alpha|beta|gamma|theta|mu|pi|sigma|omega|Omega|pm|to|%)/g,
            (match, symbol) => latexSymbols[symbol] || match,
        );
    }

    function stripLatexMarkup(value) {
        return value
            .replace(/\\frac\s*\{([^{}]*)\}\s*\{([^{}]*)\}/g, "$1/$2")
            .replace(/\\sqrt\s*\{([^{}]*)\}/g, "√($1)")
            .replace(/\\(?:text|mathrm|operatorname)\s*\{([^{}]*)\}/g, "$1")
            .replace(/\\([A-Za-z]+)/g, (match, command) => (
                latexSymbols[command] || command
            ))
            .replace(/[{}]/g, "")
    }

    function readableLatex(value) {
        return stripLatexMarkup(replaceLatexSymbols(value))
            .replace(/\s+/g, " ")
            .trim();
    }

    function normalizeInlineMath(value) {
        const normalized = replaceLatexSymbols(value)
            .replace(
                /\\\(([\s\S]*?)\\\)|\\\[([\s\S]*?)\\\]/g,
                (match, inline, display) => readableLatex(
                    inline === undefined ? display : inline,
                ),
            )
            .replace(
                /\${1,2}([^$]+?)\${1,2}/g,
                (match, expression) => readableLatex(expression),
            );
        return stripLatexMarkup(normalized);
    }

    function appendText(parent, value) {
        parent.appendChild(
            document.createTextNode(normalizeInlineMath(value)),
        );
    }

    function appendInline(parent, value) {
        const tokenPattern = /(`+)([\s\S]*?)\1|\*\*(.+?)\*\*|__(.+?)__/g;
        let lastIndex = 0;
        let match;

        while ((match = tokenPattern.exec(value)) !== null) {
            appendText(parent, value.slice(lastIndex, match.index));
            if (match[2] !== undefined) {
                const code = document.createElement("code");
                code.textContent = match[2];
                parent.appendChild(code);
            } else {
                const strong = document.createElement("strong");
                appendText(strong, match[3] || match[4]);
                parent.appendChild(strong);
            }
            lastIndex = tokenPattern.lastIndex;
        }

        appendText(parent, value.slice(lastIndex));
    }

    function listMarker(line) {
        const unordered = line.match(/^\s*[-*+]\s+(.*)$/);
        if (unordered) {
            return { type: "ul", text: unordered[1] };
        }
        const ordered = line.match(/^\s*\d+[.)]\s+(.*)$/);
        if (ordered) {
            return { type: "ol", text: ordered[1] };
        }
        return null;
    }

    function isBlockStart(line) {
        return /^(#{1,6})\s+/.test(line) || listMarker(line) !== null;
    }

    function render(markdown, target) {
        const lines = String(markdown || "").replace(/\r\n?/g, "\n").split("\n");
        target.replaceChildren();

        let index = 0;
        while (index < lines.length) {
            const line = lines[index];
            if (!line.trim()) {
                index += 1;
                continue;
            }

            const heading = line.match(/^(#{1,6})\s+(.+?)\s*#*\s*$/);
            if (heading) {
                const level = Math.min(6, heading[1].length + 3);
                const element = document.createElement(`h${level}`);
                appendInline(element, heading[2]);
                target.appendChild(element);
                index += 1;
                continue;
            }

            const firstMarker = listMarker(line);
            if (firstMarker) {
                const list = document.createElement(firstMarker.type);
                while (index < lines.length) {
                    const marker = listMarker(lines[index]);
                    if (!marker || marker.type !== firstMarker.type) {
                        break;
                    }
                    const item = document.createElement("li");
                    appendInline(item, marker.text);
                    list.appendChild(item);
                    index += 1;
                }
                target.appendChild(list);
                continue;
            }

            const paragraphLines = [];
            while (
                index < lines.length
                && lines[index].trim()
                && !isBlockStart(lines[index])
            ) {
                paragraphLines.push(lines[index].trim());
                index += 1;
            }
            const paragraph = document.createElement("p");
            appendInline(paragraph, paragraphLines.join(" "));
            target.appendChild(paragraph);
        }
    }

    window.WattWiseMarkdown = { render };
})();
