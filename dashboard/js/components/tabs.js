export function initTabs(onChange) {
  const tabButtons = Array.from(document.querySelectorAll(".tab-btn"));
  const contents = Array.from(document.querySelectorAll(".tab-content"));
  tabButtons.forEach((button) => {
    button.addEventListener("click", () => {
      const tab = button.getAttribute("data-tab");
      tabButtons.forEach((b) => b.classList.toggle("active", b === button));
      contents.forEach((c) => c.classList.toggle("active", c.getAttribute("data-content") === tab));
      if (onChange) {
        onChange(tab);
      }
    });
  });
}

