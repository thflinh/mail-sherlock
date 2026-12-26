/** The assistant's picture: an envelope in a deerstalker hat. While it works, it looks around with a magnifying glass. */
export default function Sherlock({ busy = false }: { busy?: boolean }) {
  return (
    <div className={`db-sherlock${busy ? " busy" : ""}`} aria-hidden="true">
      <svg className="ring" viewBox="0 0 84 84"><circle cx="42" cy="42" r="39" /></svg>
      <svg viewBox="0 0 64 64" fill="none" stroke="var(--ink)" strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round">
        <g className="head">
          <rect x="9" y="24" width="46" height="33" rx="15" fill="#fff" />
          {/* The flap stays between the eyes: longer lines look like angry eyebrows. */}
          <path d="m22 28.5 8.2 5.6q1.8 1.2 3.6 0l8.2-5.6" strokeWidth="2" />
          <g className="eyes" fill="var(--ink)" stroke="none"><ellipse cx="21.5" cy="45" rx="2.7" ry="3.2" /><ellipse cx="42.5" cy="45" rx="2.7" ry="3.2" /></g>
          {/* A deerstalker: front and back bills, a checked crown, and an ear flap tied up with a bow. */}
          <path d="M17 19.5C8.5 19.5 3 24.5 2 32.5q6-4 18-5ZM47 19.5c8.5 0 14 5 15 13q-6-4-18-5Z" fill="var(--primary)" />
          <path d="M13.5 27.5C11 0 53 0 50.5 27.5Z" fill="var(--primary)" />
          <path d="M18.5 13V26M45.5 13V26M15 20h7M42 20h7" strokeWidth="1.5" opacity="0.45" />
          <path d="M22.5 27.5C21.5 18 26 9.5 32 7c6 2.5 10.5 11 9.5 20.5Z" fill="var(--accent)" />
          <path d="M32 6.5C28 2.5 22 2 22 5.5s6 4 10 1c4-4 10-4.5 10-1s-6 4-10 1Z" fill="var(--accent)" strokeWidth="2" />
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
