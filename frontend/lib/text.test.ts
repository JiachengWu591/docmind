import { describe, expect, it } from "vitest";

import { about, duration, pagesText, QUESTION_LENGTH, size, withoutStars } from "./text";

describe("words on the screen", () => {
  it("takes the stars away that models put around words, and nothing else", () => {
    expect(withoutStars("- **保修**：整机 18 个月")).toBe("- 保修：整机 18 个月");
    expect(withoutStars("**a b** and **c**.")).toBe("a b and c.");
    for (const same of ["2**3 和 4**5", "a * b * c", "** 不是 **", "x**2**y", "***", "**没有结束"]) {
      expect(withoutStars(same)).toBe(same);
    }
  });

  it("leaves addresses, pictures and tags as they are: only letters", () => {
    const text = "![图](https://evil.example/x.png) [点这里](https://evil.example) <b>b</b>";
    expect(withoutStars(text)).toBe(text);
  });

  it("says how long and how large", () => {
    expect([duration(5), duration(95), duration(3700), duration(-1)]).toEqual([
      "5 秒",
      "1 分 35 秒",
      "1 小时 1 分",
      "0 秒",
    ]);
    expect([size(10), size(2048), size(1.5 * 1024 * 1024), size(50 * 1024 * 1024)]).toEqual([
      "1 KB",
      "2 KB",
      "1.5 MB",
      "50 MB",
    ]);
  });

  it("says on which pages", () => {
    expect(pagesText([3], "pdf")).toBe("第 3 页");
    expect(pagesText([7, 8], "pdf")).toBe("第 7–8 页");
    expect(pagesText([3, 7, 8, 9], undefined)).toBe("第 3、7–9 页");
    expect(pagesText([2], "pptx")).toBe("第 2 张幻灯片");
    expect(pagesText([1], "png")).toBe("图片");
  });

  it("asks again about one file, and stays within what the backend takes", () => {
    expect(about("茶.pdf", "总结一下")).toBe("《茶.pdf》：总结一下");
    expect(about("茶.pdf", "长".repeat(QUESTION_LENGTH))).toHaveLength(QUESTION_LENGTH);
  });
});
