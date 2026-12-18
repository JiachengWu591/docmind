"use client";

import type { ReactNode } from "react";

import { Dialog } from "./Dialog";

/** A question that has to be answered first. */
export function Confirm({
  title,
  children,
  action,
  no,
  onYes,
  onNo,
}: {
  title: string;
  children: ReactNode;
  action: string;
  no: string;
  onYes: () => void;
  onNo: () => void;
}) {
  return (
    <Dialog title={title} onClose={onNo}>
      <h2>{title}</h2>
      {children}
      <div className="row end">
        <button type="button" onClick={onNo} autoFocus>
          {no}
        </button>
        <button type="button" className="danger" onClick={onYes}>
          {action}
        </button>
      </div>
    </Dialog>
  );
}
