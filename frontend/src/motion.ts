import { useEffect, useLayoutEffect, useState, type RefObject } from "react";

const prefersReducedMotion = () =>
  typeof window !== "undefined" &&
  window.matchMedia("(prefers-reduced-motion: reduce)").matches;

/**
 * Spotlight cursor-tracking glow on .panel / .metric cards
 * plus restrained micro-3D perspective tilt on .metric cards.
 */
export function useSpotlightAndTilt() {
  useEffect(() => {
    if (prefersReducedMotion()) return;

    let activeCard: HTMLElement | null = null;
    let activeTilt: HTMLElement | null = null;

    const resetTilt = (el: HTMLElement | null) => {
      if (el) el.style.transform = "";
    };

    const onMove = (event: PointerEvent) => {
      const target = event.target as HTMLElement | null;
      const card = target?.closest<HTMLElement>(".panel, .metric") ?? null;

      if (card !== activeCard) {
        activeCard = card;
      }
      if (card) {
        const rect = card.getBoundingClientRect();
        card.style.setProperty("--mx", `${event.clientX - rect.left}px`);
        card.style.setProperty("--my", `${event.clientY - rect.top}px`);
      }

      const tiltCard = target?.closest<HTMLElement>(".metric") ?? null;
      if (tiltCard !== activeTilt) {
        resetTilt(activeTilt);
        activeTilt = tiltCard;
      }
      if (tiltCard) {
        const rect = tiltCard.getBoundingClientRect();
        if (rect.width > 0 && rect.height > 0) {
          const px = (event.clientX - rect.left) / rect.width - 0.5;
          const py = (event.clientY - rect.top) / rect.height - 0.5;
          tiltCard.style.transform = `perspective(760px) rotateX(${(-py * 5.2).toFixed(2)}deg) rotateY(${(px * 5.2).toFixed(2)}deg) translate3d(0, -1px, 0)`;
        }
      }
    };

    const onLeave = () => {
      resetTilt(activeTilt);
      activeTilt = null;
      activeCard = null;
    };

    document.addEventListener("pointermove", onMove, { passive: true });
    document.addEventListener("pointerleave", onLeave);
    return () => {
      document.removeEventListener("pointermove", onMove);
      document.removeEventListener("pointerleave", onLeave);
      resetTilt(activeTilt);
    };
  }, []);
}

/**
 * Fluid sliding pill indicator tracking the active sidebar nav button.
 */
export function useSlidingNavIndicator(
  navRef: RefObject<HTMLElement | null>,
  activeKey: string,
) {
  const [style, setStyle] = useState<{
    top: number;
    height: number;
    ready: boolean;
  }>({ top: 0, height: 0, ready: false });

  useLayoutEffect(() => {
    const nav = navRef.current;
    if (!nav) return;

    const measure = () => {
      const active = nav.querySelector<HTMLElement>(".nav-item.active");
      if (!active) return;
      setStyle({
        top: active.offsetTop,
        height: active.offsetHeight,
        ready: true,
      });
    };

    measure();
    window.addEventListener("resize", measure);
    return () => window.removeEventListener("resize", measure);
  }, [navRef, activeKey]);

  return style;
}

/**
 * Kinetic KPI count-up roll using easeOutExpo.
 */
export function useAnimatedNumber(target: number | null, duration = 640) {
  const [display, setDisplay] = useState<number | null>(target);

  useEffect(() => {
    if (target === null) {
      setDisplay(null);
      return;
    }
    if (prefersReducedMotion()) {
      setDisplay(target);
      return;
    }
    let frame = 0;
    const start = performance.now();
    const from = 0;

    const tick = (now: number) => {
      const progress = Math.min(1, (now - start) / duration);
      const eased = progress === 1 ? 1 : 1 - Math.pow(2, -10 * progress);
      setDisplay(Math.round(from + (target - from) * eased));
      if (progress < 1) frame = requestAnimationFrame(tick);
    };

    frame = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(frame);
  }, [target, duration]);

  return display;
}
