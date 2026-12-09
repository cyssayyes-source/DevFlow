import { useLayoutEffect, useRef, useState } from 'react';

/** Preserve reading position per session; only a reader already at the bottom follows new output. */
export function useConversationScroll(sessionKey: string) {
  const scroll = useRef<HTMLDivElement>(null);
  const [hasNewContent, setHasNewContent] = useState(false);
  const positions = useRef(new Map<string, { top: number; bottom: boolean }>());
  useLayoutEffect(() => {
    const element = scroll.current;
    if (!element) return;
    const saved = positions.current.get(sessionKey);
    setHasNewContent(false);
    let height = element.scrollHeight;
    let follow = saved?.bottom ?? true;
    let restoring = saved && !saved.bottom ? saved.top : null;
    const update = () => {
      if (follow) element.scrollTop = element.scrollHeight;
      else if (restoring !== null) {
        element.scrollTop = restoring;
        if (element.scrollHeight - element.clientHeight >= restoring) restoring = null;
      }
      else if (element.scrollHeight > height) setHasNewContent(true);
      height = element.scrollHeight;
    };
    const readPosition = () => {
      if (restoring !== null) return;
      follow = element.scrollHeight - element.clientHeight - element.scrollTop < 48;
      if (follow) setHasNewContent(false);
      positions.current.set(sessionKey, { top: element.scrollTop, bottom: follow });
    };
    const interact = () => { restoring = null; };
    element.addEventListener('scroll', readPosition);
    element.addEventListener('wheel', interact, { passive: true });
    element.addEventListener('touchstart', interact, { passive: true });
    const observer = new ResizeObserver(update);
    if (element.firstElementChild) observer.observe(element.firstElementChild);
    update();
    return () => {
      // React may already have replaced the children and clamped scrollTop during cleanup.
      if (!positions.current.has(sessionKey)) positions.current.set(sessionKey, { top: restoring ?? element.scrollTop, bottom: follow });
      observer.disconnect(); element.removeEventListener('scroll', readPosition);
      element.removeEventListener('wheel', interact); element.removeEventListener('touchstart', interact);
    };
  }, [sessionKey]);
  return { scroll, hasNewContent, showLatest: () => {
    if (scroll.current) scroll.current.scrollTop = scroll.current.scrollHeight;
    setHasNewContent(false);
  } };
}
