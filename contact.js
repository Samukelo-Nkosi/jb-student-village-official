const themeSelect = document.querySelector("#theme-select");

if (themeSelect) {
  themeSelect.value = window.JBTheme?.getChoice() || "system";
  themeSelect.addEventListener("change", event => window.JBTheme?.setChoice(event.currentTarget.value));
}