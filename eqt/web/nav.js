// Marks the sidebar link of the screen, or of the section currently on screen.
const links = [...document.querySelectorAll(".side nav a")];
const sections = links.filter((link) => link.hash && !link.hash.startsWith("#/"));

function current() {
  let found = sections[0];
  if (!location.hash) found = links.find((link) => link.hash === "#/workspace");
  else if (location.hash.startsWith("#/")) {
    found = links.find((link) => link.hash === location.hash || (link.hash === "#/operations" && location.hash.startsWith("#/operations/"))) ?? links.find((link) => link.hash === "#queue");
  } else {
    const atEnd = scrollY > 0 && innerHeight + scrollY >= document.documentElement.scrollHeight - 2;
    let best = -Infinity;
    for (const link of sections) {
      const top = document.querySelector(link.hash)?.getBoundingClientRect().top;
      if (top !== undefined && (atEnd || top <= 140) && top > best) [best, found] = [top, link];
    }
    // Short sections near the bottom never reach the top, so the clicked link wins there.
    if (atEnd) found = sections.find((link) => link.hash === location.hash) ?? found;
  }
  for (const link of links) {
    if (link === found) link.setAttribute("aria-current", "true");
    else link.removeAttribute("aria-current");
  }
}

addEventListener("scroll", current, { passive: true });
addEventListener("hashchange", current);
addEventListener("viewchange", current);
