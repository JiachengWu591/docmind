"use client";

import { useEffect, useRef, type ReactNode } from "react";

/** In front of everything else. The browser keeps the focus in it and closes it on Esc. */
export function Dialog({
  title,
  className,
  onClose,
  children,
}: {
  title: string;
  className?: string;
  onClose: () => void;
  children: ReactNode;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const shown = dialog.current;
    shown?.showModal();
    return () => shown?.close();
  }, []);
  return (
    <dialog ref={dialog} aria-label={title} className={className} onCancel={onClose}>
      {children}
    </dialog>
  );
}
