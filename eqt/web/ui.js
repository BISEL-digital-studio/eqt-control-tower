// Small DOM helpers. Text is always set as text, never as HTML.
export function el(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) if (v !== "" && v !== null) node.setAttribute(k, v);
  node.append(...children.flat(Infinity));
  return node;
}

const usd = new Intl.NumberFormat("en-US", { style: "currency", currency: "USD", maximumFractionDigits: 0 });
const int = new Intl.NumberFormat("en-US", { maximumFractionDigits: 0 });
export const money = (n) => usd.format(n);
export const count = (n) => int.format(n);
export const percent = (n) => `${(n * 100).toFixed(1).replace(/\.0$/, "")}%`;

export const mark = (kind, label) => el("span", { class: `mark ${kind}` }, el("i", { "aria-hidden": "true" }), label);

export function figure(label, kpi, format, note) {
  const value = kpi.value === null
    ? el("b", { class: "withheld" }, `Withheld: ${kpi.withheld}`)
    : el("b", { title: `${kpi.formula}. Source: ${kpi.source}` }, format(kpi.value));
  return el("div", { class: "figure" }, el("div", { class: "sub" }, label), value, el("div", { class: "small" }, note));
}
