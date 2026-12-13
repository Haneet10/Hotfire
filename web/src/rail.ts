/** A view's contents rail (`.hw-index`) follows the section (`.hw-sec`) in view. */
export function trackRail(root: HTMLElement): void {
  const links = [...root.querySelectorAll<HTMLAnchorElement>('.hw-index a')];
  const seen = new Map<string, boolean>();
  const io = new IntersectionObserver(
    (entries) => {
      for (const e of entries) seen.set(e.target.id, e.isIntersecting);
      const first = links.find((a) => seen.get(a.hash.slice(1)));
      if (!first) return;
      for (const a of links) a.setAttribute('aria-current', String(a === first));
      const rail = first.parentElement!;
      if (rail.scrollWidth > rail.clientWidth) rail.scrollTo({ left: first.offsetLeft - rail.offsetLeft - 12, behavior: 'smooth' });
    },
    { rootMargin: '-160px 0px -55% 0px' },
  );
  root.querySelectorAll('.hw-sec').forEach((s) => io.observe(s));
}
