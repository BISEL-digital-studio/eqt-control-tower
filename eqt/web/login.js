const form = document.getElementById("form");
form.onsubmit = async event => {
  event.preventDefault();
  const button = form.querySelector("button"), error = document.getElementById("error");
  button.disabled = true;
  error.textContent = "";
  const response = await fetch("/api/auth/login", { method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ username: form.username.value, password: form.password.value }) }).catch(() => null);
  if (response?.ok) return location.replace("/");
  error.textContent = (await response?.json().catch(() => null))?.detail || "The server could not be reached.";
  button.disabled = false;
};
