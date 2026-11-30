import { useEffect, type RefObject } from 'react';
import { useFocusTrap } from './useFocusTrap';

/**
 * Chrome for hand-rolled portaled overlays (drawers, wizards, sheets) that
 * don't use `Modal`: Escape-to-close, document scroll-lock and a focus-trap
 * ref for the dialog container. Attach the returned ref to the top-level
 * dialog element and give it `role="dialog"` + `aria-modal="true"`.
 */
export function useOverlayChrome<T extends HTMLElement = HTMLDivElement>(
  isOpen: boolean,
  onClose: () => void,
  options: { closeOnEscape?: boolean; enabled?: boolean } = {},
) {
  const { closeOnEscape = true, enabled = true } = options;
  const containerRef = useFocusTrap(isOpen && enabled);

  useEffect(() => {
    if (!isOpen || !enabled || !closeOnEscape) return;
    const handleKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose();
    };
    document.addEventListener('keydown', handleKeyDown);
    return () => document.removeEventListener('keydown', handleKeyDown);
  }, [isOpen, enabled, closeOnEscape, onClose]);

  useEffect(() => {
    if (!isOpen || !enabled) return;
    const previous = document.body.style.overflow;
    document.body.style.overflow = 'hidden';
    return () => {
      document.body.style.overflow = previous;
    };
  }, [isOpen, enabled]);

  return containerRef as unknown as RefObject<T>;
}
