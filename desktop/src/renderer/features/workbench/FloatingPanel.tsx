import { useEffect, useLayoutEffect, useRef, useState, type ReactNode, type RefObject } from 'react';
import { createPortal } from 'react-dom';
import './FloatingPanel.css';

export function FloatingPanel({ anchor, onClose, label, children, width = 300, side = 'top', align = 'start', className = '' }: {
  anchor: RefObject<HTMLElement | null>; onClose: () => void; label: string; children: ReactNode;
  width?: number; side?: 'top' | 'right'; align?: 'start' | 'end'; className?: string;
}) {
  const panel = useRef<HTMLDivElement>(null);
  const close = useRef(onClose);
  close.current = onClose;
  const [position, setPosition] = useState({ top: 0, left: 0 });

  useLayoutEffect(() => {
    const place = () => {
      const target = anchor.current?.getBoundingClientRect();
      const bounds = panel.current?.getBoundingClientRect();
      if (!target || !bounds) return;
      const left = side === 'right' ? target.right + 12 : align === 'end' ? target.right - bounds.width : target.left;
      const top = side === 'right' ? target.bottom - bounds.height : target.top - bounds.height - 10;
      setPosition({ left: Math.max(12, Math.min(left, innerWidth - bounds.width - 12)), top: Math.max(12, Math.min(top, innerHeight - bounds.height - 12)) });
    };
    place();
    const observer = new ResizeObserver(place);
    if (panel.current) observer.observe(panel.current);
    window.addEventListener('resize', place);
    window.addEventListener('scroll', place, true);
    return () => { observer.disconnect(); window.removeEventListener('resize', place); window.removeEventListener('scroll', place, true); };
  }, [anchor, align, side]);

  useEffect(() => {
    panel.current?.querySelector<HTMLElement>('input, [role="menuitemradio"], [role="option"], button')?.focus();
    const outside = (event: PointerEvent) => {
      if (event.target instanceof Node && !panel.current?.contains(event.target) && !anchor.current?.contains(event.target)) close.current();
    };
    const keydown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') { event.preventDefault(); close.current(); anchor.current?.focus(); }
    };
    const focusout = (event: FocusEvent) => {
      if (event.target instanceof Node && !panel.current?.contains(event.target) && !anchor.current?.contains(event.target)) close.current();
    };
    const navigate = () => close.current();
    document.addEventListener('pointerdown', outside);
    document.addEventListener('keydown', keydown);
    document.addEventListener('focusin', focusout);
    window.addEventListener('hashchange', navigate);
    return () => { document.removeEventListener('pointerdown', outside); document.removeEventListener('keydown', keydown); document.removeEventListener('focusin', focusout); window.removeEventListener('hashchange', navigate); };
  }, [anchor]);

  return createPortal(<div ref={panel} className={`wb-floating-panel ${className}`} role="dialog" aria-label={label} style={{ ...position, width }}
    onKeyDown={(event) => {
      if (event.target instanceof HTMLSelectElement) return;
      if (!['ArrowDown', 'ArrowUp', 'Home', 'End'].includes(event.key)) return;
      const elements = [...(panel.current?.querySelectorAll<HTMLButtonElement>('button[role="menuitemradio"], button[role="option"]') ?? [])].filter((button) => !button.disabled);
      if (!elements.length) return;
      if (event.target instanceof HTMLInputElement && event.key !== 'ArrowDown') return;
      event.preventDefault();
      const index = elements.indexOf(document.activeElement as HTMLButtonElement);
      const next = event.key === 'Home' ? 0 : event.key === 'End' ? elements.length - 1 : (index + (event.key === 'ArrowDown' ? 1 : -1) + elements.length) % elements.length;
      elements[next]?.focus();
    }}>{children}</div>, document.body);
}
