// 테마: 시스템 설정을 따르거나(기본) 라이트·다크를 직접 고른다. shadcn 테마는 <html class="dark">로 바뀐다.
// 고른 값은 이 브라우저에만 저장한다 (서버에 두지 않는다)

export type ThemeChoice = "system" | "light" | "dark";

export const THEMES: { value: ThemeChoice; label: string }[] = [
  { value: "system", label: "시스템" },
  { value: "light", label: "라이트" },
  { value: "dark", label: "다크" },
];

const KEY = "netrecall-theme";
const systemDark = () => window.matchMedia("(prefers-color-scheme: dark)");

export function loadTheme(): ThemeChoice {
  const saved = localStorage.getItem(KEY);
  return saved === "light" || saved === "dark" ? saved : "system";
}

export function applyTheme(choice: ThemeChoice) {
  const dark = choice === "dark" || (choice === "system" && systemDark().matches);
  document.documentElement.classList.toggle("dark", dark);
}

export function saveTheme(choice: ThemeChoice) {
  if (choice === "system") localStorage.removeItem(KEY);
  else localStorage.setItem(KEY, choice);
  applyTheme(choice);
}

// 앱을 그리기 전에 한 번 부른다. "시스템"이면 시스템 설정이 바뀔 때도 따라간다
export function initTheme() {
  applyTheme(loadTheme());
  systemDark().addEventListener("change", () => applyTheme(loadTheme()));
}
