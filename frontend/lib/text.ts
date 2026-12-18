/** Small things about words on the screen. */

/**
 * An answer as plain text. Models like to put ** around words although nobody asked: only these
 * marks are taken away, everything else stays as it was written. Not between letters or digits,
 * where ** may be a power: 2**3.
 */
export function withoutStars(text: string): string {
  return text.replace(/(^|[^\w*)\]])\*\*(?=\S)([^*\n]+?)(?<=\S)\*\*(?![\w*])/gm, "$1$2");
}

/** 95 → "1 分 35 秒" */
export function duration(seconds: number): string {
  const whole = Math.max(0, Math.floor(seconds));
  const hours = Math.floor(whole / 3600);
  const minutes = Math.floor((whole % 3600) / 60);
  if (hours) return `${hours} 小时 ${minutes} 分`;
  return minutes ? `${minutes} 分 ${whole % 60} 秒` : `${whole} 秒`;
}

export function size(bytes: number): string {
  if (bytes < 1024 * 1024) return `${Math.max(1, Math.round(bytes / 1024))} KB`;
  return `${(bytes / 1024 / 1024).toFixed(bytes < 10 * 1024 * 1024 ? 1 : 0)} MB`;
}

/** "12月19日 00:00", where the person is, or in another time zone. */
export function moment(at: string, timeZone?: string): string {
  const date = new Date(at);
  if (Number.isNaN(date.getTime())) return "过一阵";
  const parts = new Intl.DateTimeFormat("zh-CN", {
    month: "numeric",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
    hourCycle: "h23",
    timeZone,
  }).formatToParts(date);
  const { month, day, hour, minute } = Object.fromEntries(
    parts.map((part) => [part.type, part.value]),
  );
  return `${month}月${day}日 ${hour}:${minute}`;
}

/** "第 3 页", "第 3–5 页", "第 3、7 页"; slides are counted as slides. */
export function pagesText(pages: number[], kind: string | undefined): string {
  const parts: string[] = [];
  for (let i = 0; i < pages.length; ) {
    let end = i;
    while (pages[end + 1] === pages[end] + 1) end += 1;
    parts.push(end > i ? `${pages[i]}–${pages[end]}` : `${pages[i]}`);
    i = end + 1;
  }
  if (kind === "png" || kind === "jpeg") return "图片";
  return `第 ${parts.join("、")} ${kind === "pptx" ? "张幻灯片" : "页"}`;
}

export const QUESTION_LENGTH = 1000;

/** Asking again, about one of the files that could have been meant. */
export function about(filename: string, question: string): string {
  return `《${filename}》：${question}`.slice(0, QUESTION_LENGTH);
}
