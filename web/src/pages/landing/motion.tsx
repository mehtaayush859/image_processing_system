import { clsx } from "clsx";
import { useEffect, useRef, useState, type ReactNode, type RefObject } from "react";

/*
 * Motion for the landing page: scroll reveals, count-ups and "start when visible". Every effect
 * degrades to the final state: without IntersectionObserver (old browsers, tests) content counts
 * as visible, and with reduced motion nothing moves or counts.
 */

/** Whether the visitor asked the system for reduced motion. */
export function prefersReducedMotion(): boolean {
  return (
    typeof globalThis.matchMedia === "function" &&
    globalThis.matchMedia("(prefers-reduced-motion: reduce)").matches
  );
}

/**
 * A ref to attach, and whether that element has entered the viewport. Once true it stays true,
 * so an animation plays once and never resets while scrolling.
 */
export function useInView<T extends Element>(): [RefObject<T | null>, boolean] {
  const ref = useRef<T>(null);
  const [inView, setInView] = useState(() => typeof IntersectionObserver === "undefined");

  useEffect(() => {
    const element = ref.current;
    if (inView || !element) return;
    const observer = new IntersectionObserver(
      (entries) => {
        if (entries.some((entry) => entry.isIntersecting)) {
          setInView(true);
          observer.disconnect();
        }
      },
      { threshold: 0.15, rootMargin: "0px 0px -40px 0px" },
    );
    observer.observe(element);
    return () => {
      observer.disconnect();
    };
  }, [inView]);

  return [ref, inView];
}

const DELAYS = ["", "delay-100", "delay-200", "delay-300"] as const;

/** Fades and lifts its content into place the first time it scrolls into view. */
export function Reveal({
  children,
  delay = 0,
  className,
}: {
  children: ReactNode;
  /** Stagger step, 0-3 (100 ms each), for items in a row. */
  delay?: 0 | 1 | 2 | 3;
  className?: string;
}) {
  const [ref, inView] = useInView<HTMLDivElement>();
  return (
    <div
      ref={ref}
      className={clsx(
        "transition duration-700 ease-[cubic-bezier(0.22,1,0.36,1)] motion-reduce:transform-none motion-reduce:opacity-100",
        DELAYS[delay],
        inView ? "translate-y-0 opacity-100" : "translate-y-6 opacity-0",
        className,
      )}
    >
      {children}
    </div>
  );
}
