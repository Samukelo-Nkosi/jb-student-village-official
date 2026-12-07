(() => {
  const storageKey = "jb-student-village-theme-v2";
  const previousStorageKey = "jb-student-village-theme";
  const root = document.documentElement;
  const colorPreference = window.matchMedia("(prefers-color-scheme: dark)");
  let choice = "light";

  try {
    const savedChoice = localStorage.getItem(storageKey);
    if (["system", "light", "dark"].includes(savedChoice)) {
      choice = savedChoice;
    } else {
      const previousChoice = localStorage.getItem(previousStorageKey);
      if (["light", "dark"].includes(previousChoice)) choice = previousChoice;
      localStorage.setItem(storageKey, choice);
    }
  } catch {
    choice = "light";
  }

  function updateThemeColor() {
    const dark = choice === "dark" || (choice === "system" && colorPreference.matches);
    const meta = document.querySelector('meta[name="theme-color"]');
    if (meta) meta.content = dark ? "#201a16" : "#f6f2ec";
  }

  function setChoice(nextChoice) {
    if (!["system", "light", "dark"].includes(nextChoice)) return;
    choice = nextChoice;
    root.dataset.theme = choice;
    try {
      localStorage.setItem(storageKey, choice);
    } catch {}
    updateThemeColor();
  }

  root.dataset.theme = choice;
  window.JBTheme = { getChoice: () => choice, setChoice };
  updateThemeColor();
  colorPreference.addEventListener("change", updateThemeColor);
})();
