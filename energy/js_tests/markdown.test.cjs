const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");

class FakeNode {
    constructor(tagName, text = "") {
        this.tagName = tagName;
        this.children = [];
        this.value = text;
    }

    appendChild(node) {
        this.children.push(node);
        return node;
    }

    replaceChildren() {
        this.children = [];
    }

    set textContent(value) {
        this.children = [new FakeNode("#text", String(value))];
    }

    get textContent() {
        if (this.tagName === "#text") {
            return this.value;
        }
        return this.children.map((child) => child.textContent).join("");
    }

    set innerHTML(_) {
        throw new Error("Untrusted HTML must not be inserted.");
    }
}

function loadRenderer() {
    const sourcePath = path.join(__dirname, "..", "static", "energy", "markdown.js");
    const source = fs.readFileSync(sourcePath, "utf8");
    const document = {
        createElement: (tagName) => new FakeNode(tagName),
        createTextNode: (text) => new FakeNode("#text", text),
    };
    const window = {};

    vm.runInNewContext(source, { document, window });
    return window.WattWiseMarkdown.render;
}

function descendantTags(node) {
    return node.children.flatMap((child) => (
        child.tagName === "#text"
            ? []
            : [child.tagName, ...descendantTags(child)]
    ));
}

test("renders supported Markdown and simplifies common LaTeX", () => {
    const render = loadRenderer();
    const target = new FakeNode("div");
    render(
        [
            "# Energy summary",
            "",
            "**High use** was observed.",
            "",
            "- Check the `meter` reading.",
            "- Change from $5 \\rightarrow 8$.",
            "- Formula \\(\\alpha \\leq 3\\).",
            "- Unsupported command \\omega is simplified.",
            "",
            "1. Review usage",
            "2. Compare readings",
            "",
            "Calculated: $E \\approx 4 \\times 2$.",
        ].join("\n"),
        target,
    );

    const tags = descendantTags(target);
    assert.ok(tags.includes("h4"));
    assert.ok(tags.includes("strong"));
    assert.ok(tags.includes("ul"));
    assert.ok(tags.includes("ol"));
    assert.ok(tags.includes("code"));
    assert.match(target.textContent, /Change from 5 → 8\./);
    assert.match(target.textContent, /Formula α ≤ 3\./);
    assert.match(target.textContent, /Unsupported command ω is simplified\./);
    assert.match(target.textContent, /Calculated: E ≈ 4 × 2\./);
    assert.doesNotMatch(target.textContent, /\\rightarrow|\\approx|\$/);
});

test("renders HTML-like Gemini output as text, never as elements", () => {
    const render = loadRenderer();
    const target = new FakeNode("div");
    const hostileText = '<img src=x onerror="alert(1)"><script>alert(2)</script>';

    render(hostileText, target);

    assert.deepEqual(descendantTags(target), ["p"]);
    assert.equal(target.textContent, hostileText);
});
