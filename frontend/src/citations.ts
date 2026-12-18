// Clickable citations: turn the [n] markers in an answer into buttons, and find the cited sentence in a passage.

const MARKER = /\[(\d+(?:\s*[,–-]\s*\d+)*)\]/g;

/** Replace each known citation number inside a [..] marker with a button. The input must already be sanitised:
 * buttons are built as DOM nodes, never from model text, and markers inside code stay text. */
export function linkCitations(html: string, refs: Set<number>): string {
  if (refs.size === 0) return html;
  const doc = new DOMParser().parseFromString(`<body>${html}</body>`, "text/html");
  const walker = doc.createTreeWalker(doc.body, NodeFilter.SHOW_TEXT);
  const nodes: Text[] = [];
  for (let n = walker.nextNode(); n; n = walker.nextNode()) {
    if (!(n.parentElement?.closest("code, pre"))) nodes.push(n as Text);
  }
  for (const node of nodes) {
    const text = node.data;
    MARKER.lastIndex = 0;
    if (!MARKER.test(text)) continue;
    MARKER.lastIndex = 0;
    const frag = doc.createDocumentFragment();
    let last = 0;
    let linked = false;
    for (let m = MARKER.exec(text); m; m = MARKER.exec(text)) {
      const numbers = m[1].match(/\d+/g)!.map(Number);
      if (!numbers.some((n) => refs.has(n))) continue;
      frag.append(text.slice(last, m.index), "[");
      for (const part of m[1].split(/(\d+)/)) {
        if (/^\d+$/.test(part) && refs.has(Number(part))) {
          const button = doc.createElement("button");
          button.type = "button";
          button.className = "cite-ref";
          button.dataset.ref = part;
          button.setAttribute("aria-label", `Source ${part}`);
          button.textContent = part;
          frag.append(button);
        } else if (part) {
          frag.append(part);
        }
      }
      frag.append("]");
      last = m.index + m[0].length;
      linked = true;
    }
    if (!linked) continue;
    frag.append(text.slice(last));
    node.replaceWith(frag);
  }
  return doc.body.innerHTML;
}

/** Locate `needle` in `text`, ignoring differences in whitespace; returns offsets into the original text. */
function findLoose(text: string, needle: string): [number, number] | null {
  const want = needle.replace(/\s+/g, " ").trim();
  if (!want) return null;
  let flat = "";
  const origin: number[] = []; // origin[i] = index in `text` of flat[i]
  for (let i = 0; i < text.length; i++) {
    if (/\s/.test(text[i])) {
      if (flat.endsWith(" ")) continue;
      flat += " ";
    } else {
      flat += text[i];
    }
    origin.push(i);
  }
  const at = flat.indexOf(want);
  if (at < 0) return null;
  return [origin[at], origin[at + want.length - 1] + 1];
}

/** Split a passage around the cited sentence, falling back to the snippet without its "..." ends. */
export function markSentence(text: string, sentence: string, snippet: string): { before: string; mark: string; after: string } | null {
  const trimmedSnippet = snippet.replace(/^\.\.\.\s*/, "").replace(/\s*\.\.\.$/, "");
  const span = findLoose(text, sentence) ?? findLoose(text, trimmedSnippet);
  if (!span) return null;
  return { before: text.slice(0, span[0]), mark: text.slice(span[0], span[1]), after: text.slice(span[1]) };
}
