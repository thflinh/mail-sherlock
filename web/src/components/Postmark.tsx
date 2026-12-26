/** A post office stamp with three short lines, like "until / 1 / Jan". */
export default function Postmark({ lines: [top, middle, bottom] }: { lines: string[] }) {
  return (
    <svg className="db-postmark" viewBox="0 0 84 84" aria-hidden="true">
      {/* Uneven rings, like ink on paper. */}
      <filter id="db-ink"><feTurbulence baseFrequency="0.09" numOctaves="2" /><feDisplacementMap in="SourceGraphic" scale="2.2" /></filter>
      <g filter="url(#db-ink)">
        <circle cx="42" cy="42" r="39" strokeWidth="2.5" />
        <circle cx="42" cy="42" r="34.5" strokeWidth="1" />
      </g>
      <text x="42" y="25">{top}</text>
      <text x="42" y="53" className={middle.length > 3 ? "big time" : "big"}>{middle}</text>
      <text x="42" y="66">{bottom}</text>
    </svg>
  );
}
