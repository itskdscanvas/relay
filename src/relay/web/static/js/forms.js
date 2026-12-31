// Shows the submitting state and stops double submits. Forms work the same without it.
for (const form of document.querySelectorAll("form[data-busy]")) {
  const button = form.querySelector("button[type=submit]");
  const label = button.textContent;

  form.addEventListener("submit", (event) => {
    if (button.getAttribute("aria-disabled") === "true") {
      event.preventDefault();
      return;
    }
    // aria-disabled rather than disabled, so keyboard focus stays on the button.
    button.setAttribute("aria-disabled", "true");
    button.textContent = form.dataset.busy;
  });

  // The browser may restore this page from memory when the visitor goes back.
  window.addEventListener("pageshow", () => {
    button.removeAttribute("aria-disabled");
    button.textContent = label;
  });
}
