/** The assistant's picture: an envelope with a hat. While it works, it looks around with a magnifying glass. */
export default function Sherlock({ busy = false }: { busy?: boolean }) {
  return (
    <div className={`db-sherlock${busy ? " busy" : ""}`} aria-hidden="true">
      <svg className="ring" viewBox="0 0 84 84"><circle cx="42" cy="42" r="39" /></svg>
      <svg viewBox="0 0 64 64" fill="none" stroke="var(--ink)" strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round">
        <g className="head">
          <rect x="9" y="25" width="46" height="31" rx="9" fill="#fff" />
          <path d="M12 29.5 29 41.4q3 2 6 0L52 29.5" />
          <g className="eyes" fill="var(--ink)" stroke="none"><ellipse cx="21.5" cy="45" rx="2.7" ry="3.2" /><ellipse cx="42.5" cy="45" rx="2.7" ry="3.2" /></g>
          <path d="M15 24C15 9 49 9 49 24Z" fill="var(--primary)" />
          <path d="M24 13.6q-3 5-3 10M40 13.6q3 5 3 10M32 12.6V24" strokeWidth="1.5" opacity="0.45" />
          <path d="M6 27.5q3-6.5 12-6.5h28q9 0 12 6.5-6-2-12-2H18q-6 0-12 2Z" fill="var(--accent)" />
          <circle cx="32" cy="10.5" r="3" fill="var(--accent)" />
        </g>
        <g className="glass">
          <path d="m49 53 7 7.5" strokeWidth="4" />
          <circle cx="42.5" cy="45.5" r="9" fill="var(--primary-soft)" fillOpacity="0.55" />
          <ellipse cx="42.5" cy="45.5" rx="4" ry="4.8" fill="var(--ink)" stroke="none" />
        </g>
      </svg>
    </div>
  );
}
