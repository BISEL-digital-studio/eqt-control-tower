// Says which data is on screen, and starts or leaves the walkthrough.
import { el } from "./ui.js";
import { api } from "./api.js";
import { role } from "./identity.js";

const COPY = {
  recorded: ["Saved run, read only", "Start a walkthrough to work the merchant case yourself, on a practice copy. It replays saved AI output and sends nothing."],
  walkthrough: ["Practice copy", "Synthetic data and saved AI replies. Nothing is sent to anyone."],
};

export function banner(mode, refresh, { start = true } = {}) {
  document.getElementById("mode-chip").textContent = mode === "walkthrough" ? "Walkthrough" : "Read-only";
  document.getElementById("mode-note").textContent = mode === "walkthrough"
    ? "Walkthrough on a local copy of the case." : "Read-only snapshot of a recorded run.";
  const [title, text] = COPY[mode];
  const error = el("p", { class: "problem", role: "alert" });
  const button = (label, method, cls, done) => {
    const b = el("button", { type: "button", class: `btn ${cls}` }, label);
    b.addEventListener("click", async () => {
      b.disabled = true;
      b.textContent = "Working…";
      try {
        await api(method, "/api/walkthrough", method === "POST" ? { simulated: true } : null);
        await refresh(done);
      } catch (err) {
        error.textContent = `That did not work: ${err.message}`;
        b.disabled = false;
        b.textContent = label;
      }
    });
    return b;
  };
  // Restarting is a demo control, not part of anyone's work, so it stays folded away.
  const starts = ["analyst", "manager"].includes(role()), ends = ["manager", "admin"].includes(role());
  const controls = [starts ? button("Start over", "POST", "", "Walkthrough reset to the point before any decision.") : "",
    ends ? button("Back to recorded run", "DELETE", "", "Showing the recorded run.") : ""].filter(Boolean);
  const actions = mode === "recorded"
    ? (start && starts ? [button("Start walkthrough", "POST", "primary", "Walkthrough started. The merchant case is waiting for a decision.")] : [])
    : controls.length ? [el("details", {}, el("summary", { class: "small" }, "Demo controls"), el("div", { class: "actions" }, controls))] : [];
  return el("section", { class: `banner ${mode}`, "aria-label": "Data on screen" },
    el("div", {}, el("strong", {}, title), el("p", {}, text), error),
    el("div", { class: "actions" }, actions));
}
