import { useEffect, useRef, useState } from "react";

/** A ref for an element, and whether it has been on the screen. With "-45% 0px", it has to come to the middle. */
export function useSeen<T extends Element>(margin = "-20% 0px") {
  const ref = useRef<T>(null);
  const [seen, setSeen] = useState(false);
  useEffect(() => {
    const observer = new IntersectionObserver(([entry]) => {
      if (!entry.isIntersecting) return;
      setSeen(true);
      observer.disconnect();
    }, { rootMargin: margin });
    observer.observe(ref.current!);
    return () => observer.disconnect();
  }, [margin]);
  return [ref, seen] as const;
}
