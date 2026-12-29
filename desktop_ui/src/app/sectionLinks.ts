import { useEffect, useRef } from 'react';
import { useLocation } from 'react-router-dom';

/**
 * Makes "/page#name" open the section whose heading has the id "name-heading":
 * scrolls it into view and moves the focus to the heading, once per navigation.
 * `ready` is true when the headings are on the page.
 */
export function useSectionLinks(ready: boolean) {
  const { hash, key } = useLocation();
  const name = hash.slice(1);
  const focusAtStart = useRef<Element | null>(null);
  const lastName = useRef('');
  const openedBy = useRef<Element | null>(null);

  useEffect(() => { focusAtStart.current = document.activeElement; }, [key]);

  useEffect(() => {
    if (!ready) return undefined;
    const cameFrom = lastName.current;
    lastName.current = name;
    const focused = document.activeElement;
    if (!name) {
      // Back from a section to the page itself: the focus returns to the link.
      if (cameFrom && focused?.id === `${cameFrom}-heading`) {
        const links = [...document.querySelectorAll<HTMLElement>(`main a[href$="#${cameFrom}"]`)];
        (links.find((link) => link === openedBy.current) ?? links[0])?.focus();
      }
      return undefined;
    }
    const heading = document.getElementById(`${name}-heading`);
    // The user went somewhere else, for example to the menu, during the load.
    const moved = focused !== focusAtStart.current && focused !== document.body;
    if (!heading || moved) return undefined;
    openedBy.current = focusAtStart.current;
    const show = () => heading.scrollIntoView({ block: 'start' });
    heading.tabIndex = -1;
    heading.focus({ preventScroll: true });
    show();
    // Other sections still load and change the layout. Keep this one in view
    // until the user does something. With two columns, a section can grow and
    // move this one while the height of the page stays the same.
    const observer = new ResizeObserver(show);
    document.querySelectorAll('main, main section').forEach((part) => observer.observe(part));
    const stop = () => observer.disconnect();
    const inputs = ['wheel', 'touchstart', 'pointerdown', 'keydown'];
    inputs.forEach((type) => window.addEventListener(type, stop, { passive: true }));
    return () => {
      stop();
      inputs.forEach((type) => window.removeEventListener(type, stop));
    };
  }, [key, name, ready]);
}
