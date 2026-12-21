'use client';

import { useEffect, useRef } from 'react';

/**
 * Closes a menu on an outside click, on focus leaving it (Tab), or on Escape, which hands
 * the focus back to its trigger. `setOpen` may change on every render (an inline callback):
 * the listeners read the latest one.
 */
export function useDismiss<T extends HTMLElement = HTMLDivElement>(open: boolean, setOpen: (open: boolean) => void) {
  const ref = useRef<T>(null);
  const triggerRef = useRef<HTMLButtonElement>(null);
  const setOpenRef = useRef(setOpen);
  setOpenRef.current = setOpen;
  useEffect(() => {
    if (!open) return;
    const outside = (target: EventTarget | null) =>
      !!ref.current && !(target instanceof Node && ref.current.contains(target));
    const onDown = (e: MouseEvent) => {
      if (outside(e.target)) setOpenRef.current(false);
    };
    const onFocus = (e: FocusEvent) => {
      if (outside(e.target)) setOpenRef.current(false);
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== 'Escape') return;
      setOpenRef.current(false);
      triggerRef.current?.focus();
    };
    document.addEventListener('mousedown', onDown);
    document.addEventListener('focusin', onFocus);
    document.addEventListener('keydown', onKey);
    return () => {
      document.removeEventListener('mousedown', onDown);
      document.removeEventListener('focusin', onFocus);
      document.removeEventListener('keydown', onKey);
    };
  }, [open]);
  return { ref, triggerRef };
}
