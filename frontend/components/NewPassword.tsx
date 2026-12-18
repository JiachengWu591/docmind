"use client";

import { useId } from "react";

const LEAST = 12;

/** Two fields for a password that is chosen now. `chosen` reads them. */
export function NewPassword({ label, focus = false }: { label: string; focus?: boolean }) {
  const ids = useId();
  return (
    <>
      <label htmlFor={`${ids}p`}>
        {label}，至少 {LEAST} 个字符
      </label>
      <input
        id={`${ids}p`}
        name="password"
        type="password"
        autoComplete="new-password"
        minLength={LEAST}
        maxLength={128}
        required
        autoFocus={focus}
      />
      <label htmlFor={`${ids}a`}>再输一次</label>
      <input id={`${ids}a`} name="again" type="password" autoComplete="new-password" required />
    </>
  );
}

export const DIFFERENT = "两次输入的密码不一样。";

/** The password, or null if the two are not the same. */
export function chosen(form: FormData): string | null {
  const password = String(form.get("password"));
  return password === form.get("again") ? password : null;
}
