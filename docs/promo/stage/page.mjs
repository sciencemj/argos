// What runs inside the app's page: the DOM as it stands, and the app's CSS for a copy of it
// that has no scripts, no pointer and no focus of its own.

/** The states a copy cannot have by itself become attributes: `data-is-hover` and so on. */
const PSEUDO = ["hover", "active", "focus", "focus-visible", "focus-within"];

/** Shooting and showing under the same rule: nothing moves by itself. */
export const STILL =
  "*,*::before,*::after{animation:none!important;transition:none!important;caret-color:transparent!important}";

/** The page's own style sheets as text, with those states rewritten. Fonts stay links. */
export async function styles() {
  let css = "";
  for (const el of document.querySelectorAll("link[rel=stylesheet], style:not([data-stage])")) {
    if (el.tagName === "STYLE") css += `${el.textContent}\n`;
    else if (new URL(el.href).origin === location.origin) css += `${await (await fetch(el.href)).text()}\n`;
  }
  const fonts = [...document.querySelectorAll("link[rel=stylesheet]")]
    .map((el) => el.href)
    .filter((href) => new URL(href).origin !== location.origin);
  return { css, fonts };
}

/** A copy is shown on phones and in a renderer without a mouse: it looks like this Mac's. */
export function rewrite(css) {
  return css // the media first: "(hover:hover)" has a ":hover" in it
    .replace(/\(\s*(hover:\s*hover|pointer:\s*fine|prefers-reduced-motion:\s*no-preference)\s*\)/g, "(min-width:0px)")
    .replace(/\(\s*prefers-reduced-motion:\s*reduce\s*\)/g, "(max-width:0px)")
    .replace(/(?<!\\):(hover|active|focus-visible|focus-within|focus)(?![\w-])/g, "[data-is-$1]");
}

/** The document as HTML without scripts, plus its pictures by name. */
export async function serialize(pseudo) {
  if (document.querySelector(":modal")) throw new Error("a modal dialog: a copy would not show it in place");
  const live = document.documentElement;
  const copy = live.cloneNode(true);
  const from = [live, ...live.querySelectorAll("*")];
  const to = [copy, ...copy.querySelectorAll("*")];
  const assets = {};
  const keep = async (data) => {
    const hash = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(data));
    const name = [...new Uint8Array(hash)].slice(0, 6).map((b) => b.toString(16).padStart(2, "0")).join("");
    assets[name] = data;
    return `asset:${name}`;
  };
  const drop = [];
  for (const [i, el] of from.entries()) {
    const out = to[i];
    for (const name of pseudo) if (el.matches(`:${name}`)) out.setAttribute(`data-is-${name}`, "");
    out.removeAttribute("title"); // no tooltips over a film
    if (el.scrollTop || el.scrollLeft) out.setAttribute("data-scroll", `${el.scrollLeft},${el.scrollTop}`);
    if (el.matches("script, link, style, noscript, meta:not([charset])")) drop.push(out);
    else if (el.tagName === "TEXTAREA") out.textContent = el.value;
    else if (el.tagName === "INPUT") {
      out.setAttribute("value", el.value);
      out.toggleAttribute("checked", el.checked);
      out.removeAttribute("autofocus");
    } else if (el.tagName === "IMG") {
      let data = el.currentSrc || el.src;
      if (!data.startsWith("data:")) {
        const blob = await (await fetch(data)).blob();
        data = await new Promise((done) => {
          const reader = new FileReader();
          reader.onload = () => done(reader.result);
          reader.readAsDataURL(blob);
        });
      }
      out.setAttribute("src", await keep(data));
    } else if (el.tagName === "CANVAS") {
      const img = document.createElement("img");
      for (const a of el.attributes) img.setAttribute(a.name, a.value);
      img.setAttribute("src", await keep(el.toDataURL()));
      out.replaceWith(img);
    }
  }
  for (const out of drop) out.remove();
  // Two texts next to each other are shaped apart; HTML would join them.
  const texts = document.createTreeWalker(copy, NodeFilter.SHOW_TEXT);
  while (texts.nextNode()) if (texts.currentNode.nextSibling?.nodeType === 3) texts.currentNode.after(new Comment(""));
  return { html: `<!doctype html>${copy.outerHTML}`, assets };
}

export const PSEUDO_STATES = PSEUDO;

/** One state as a document of its own: for an iframe's `srcdoc`. */
export function standalone(shot, state) {
  const fonts = shot.fonts.map((href) => `<link rel="stylesheet" href="${href}">`).join("");
  return state.html
    .replace(/asset:([0-9a-f]{12})/g, (_, name) => shot.assets[name])
    .replace(/<head>/, () => `<head>${fonts}<style>${shot.css}\n${STILL}</style>`);
}

/** Scroll offsets are not part of HTML: put them back once the copy is laid out. */
export function scroll(doc) {
  for (const el of doc.querySelectorAll("[data-scroll]")) {
    const [left, top] = el.dataset.scroll.split(",").map(Number);
    el.scrollTo({ left, top, behavior: "instant" });
  }
}
