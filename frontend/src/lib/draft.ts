// 쓰던 답안을 이 브라우저에 임시 저장한다 (설계서 §E-1). 서버에는 저장하지 않는다.
// 원래 질문은 카드 id로, 변형 질문은 질문 id로 저장한다(다시 만들면 다른 질문이다). 제출에 성공하면 지운다

const PREFIX = "netrecall-draft:";

export const draftKey = {
  card: (cardId: number) => `card:${cardId}`,
  question: (questionId: number) => `question:${questionId}`,
};

export function loadDraft(key: string): string {
  try {
    return localStorage.getItem(PREFIX + key) ?? "";
  } catch {
    return ""; // 저장소를 쓸 수 없는 브라우저(사생활 보호 모드 등)에서는 임시 저장 없이 동작한다
  }
}

export function saveDraft(key: string, text: string) {
  try {
    if (text.trim() === "") localStorage.removeItem(PREFIX + key);
    else localStorage.setItem(PREFIX + key, text);
  } catch {
    // 위와 같다
  }
}

export function clearDraft(key: string) {
  saveDraft(key, "");
}
