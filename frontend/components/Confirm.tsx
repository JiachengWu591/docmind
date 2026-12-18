"use client";

import { useEffect, useRef, type ReactNode } from "react";

/** A question that has to be answered first. The browser keeps the focus in it and closes it on Esc. */
export function Confirm({
  title,
  children,
  action,
  onYes,
  onNo,
}: {
  title: string;
  children: ReactNode;
  action: string;
  onYes: () => void;
  onNo: () => void;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const shown = dialog.current;
    shown?.showModal();
    return () => shown?.close();
  }, []);
  return (
    <dialog ref={dialog} aria-label={title} onCancel={onNo}>
      <h2>{title}</h2>
      {children}
      <div className="row end">
        <button type="button" onClick={onNo} autoFocus>
          不删
        </button>
        <button type="button" className="danger" onClick={onYes}>
          {action}
        </button>
      </div>
    </dialog>
  );
}
