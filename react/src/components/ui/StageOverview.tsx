// Adapted from the numbered card layout in MotionUIKit Syntra stage-list and stage-card-body.
// The reported order is retained; this is not a dependency graph or a live execution timeline.
import "./ui-review.css";
export type StageItem = { title: string; status: string; tone: "ok" | "warn" | "bad" | "neutral" };
export default function StageOverview({ stages }: { stages: StageItem[] }) {
  if (!stages.length) return null;
  return (
    <ol className="smhui-stages" aria-label="Reported pipeline stages in source order">
      {stages.map((stage, index) => (
        <li className={`smhui-stage smhui-stage--${stage.tone}`} key={index}>
          <span className="smhui-stage-index" aria-hidden="true">{String(index + 1).padStart(2, "0")}</span>
          <div><strong>{stage.title}</strong><small>{stage.status}</small></div>
        </li>
      ))}
    </ol>
  );
}
