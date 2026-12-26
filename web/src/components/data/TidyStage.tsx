import clsx from "clsx";

const MESS = [
  [[-7, 6, -9, 78], [5, -5, 6, 46], [-4, 9, 12, 62], [9, -4, -7, 38]],
  [[4, -8, 7, 58], [-9, 6, -5, 70], [6, -6, 8, 40], [-6, 5, 10, 54]],
  [[-5, 9, 11, 70], [7, 4, -8, 52], [-8, -7, 5, 74], [5, 8, -6, 44]],
  [[8, -5, -6, 50], [-6, 7, 9, 64], [4, 6, -10, 48], [-9, -6, 7, 60]],
];
const TINT = ["#E3A78F", "#EBC27A", "#CDBFAF", "#D9B7A8"];

export default function TidyStage({ className }: { className?: string }) {
  return (
    <div aria-hidden className={clsx("relative w-full max-w-[380px] overflow-hidden rounded-2xl border border-line bg-[#FFFCF7] p-4 shadow-[var(--shadow-paper)]", className)}>
      <div className="grid grid-cols-4 gap-3 border-b border-line pb-3">
        {[0, 1, 2, 3].map((c) => <span key={c} className="h-2.5 w-2/3 rounded-full bg-ink/75" />)}
      </div>
      <div className="mt-3.5 space-y-3.5">
        {MESS.map((row, r) => (
          <div key={r} className="grid grid-cols-4 gap-3">
            {row.map(([x, y, turn, width], c) => (
              <span key={c} className="idrak-tidy h-2.5 rounded-full"
                style={{ "--x": `${x}px`, "--y": `${y}px`, "--turn": `${turn}deg`, "--from": TINT[(r + c) % 4], width: `${width}%`, animationDelay: `${c * 0.42 + r * 0.05}s` } as React.CSSProperties} />
            ))}
          </div>
        ))}
      </div>
      <span className="idrak-beam absolute inset-y-0 w-16" />
    </div>
  );
}
