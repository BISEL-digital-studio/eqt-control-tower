// Who is signed in, as the server says. What a person may do is decided there, not here.
import { el } from "./ui.js";

const response = await fetch("/api/auth/me");
if (!response.ok) location.replace("/login.html");
export const me = response.ok ? await response.json() : { name: "", role: "analyst", title: "" };

export const PEOPLE = {
  manager: { name: "Dana", title: "Operations Manager" },
  analyst: { name: "Alex", title: "Quality Analyst" },
  reviewer: { name: "Rita", title: "Independent Reviewer" },
  operator: { name: "Operator", title: "Quality Operator" },
  admin: { name: "Administrator", title: "Administrator" },
};
PEOPLE[me.role] = { name: me.name, title: me.title };
export const who = role => `${PEOPLE[role].name} (${PEOPLE[role].title})`;
export const role = () => me.role;
export const actor = () => me.actor;

document.getElementById("identity").textContent = me.actor || "";
document.getElementById("sign-out").onclick = async () => {
  await fetch("/api/auth/logout", { method: "POST" });
  location.replace("/login.html");
};

// Shown in place of a name field: the server records the signed-in account.
export const signature = () => el("p", { class: "small" }, `Recorded as ${actor()}.`);
