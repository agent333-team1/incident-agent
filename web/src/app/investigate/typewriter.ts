import { useEffect, useState } from "react";

/** 글자가 하나씩 써지는 효과 */
export function useTypewriter(text: string, start = true, speed = 26) {
  const [n, setN] = useState(0);
  useEffect(() => {
    if (!start || n >= text.length) return;
    const id = setTimeout(() => setN((x) => x + 1), speed);
    return () => clearTimeout(id);
  }, [n, start, text, speed]);
  return n;
}
