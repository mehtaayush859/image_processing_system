import { useCallback, useEffect, useState } from "react";

/**
 * Step from 0 up to `total`, one step every `delayMs`, for the landing page's scripted demos.
 * Nothing advances while `running` is false (e.g. until the demo scrolls into view). `restart`
 * plays the sequence again; the timer is cleared on unmount, so a demo that leaves the screen
 * never updates state afterwards.
 */
export function useTimedSteps(total: number, delayMs: number, running = true) {
  const [step, setStep] = useState(0);

  useEffect(() => {
    if (!running || step >= total) return;
    const timer = setTimeout(() => {
      setStep((current) => current + 1);
    }, delayMs);
    return () => {
      clearTimeout(timer);
    };
  }, [step, total, delayMs, running]);

  const restart = useCallback(() => {
    setStep(0);
  }, []);

  return { step, done: step >= total, restart };
}
