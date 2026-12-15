// A bar filled to `percent` (0–100) with a text label above it.
// role="progressbar" tells a screen reader what the bar shows; the label and number name it.
export default function ProgressBar({ label, percent }) {
  const rounded = Math.round(percent);
  return (
    // aria-valuetext: a screen reader says the label's words (frames, MB), not only the percentage
    <div className="progress" role="progressbar" aria-label={label} aria-valuemin={0} aria-valuemax={100} aria-valuenow={rounded} aria-valuetext={`${rounded}%: ${label}`}>
      <div className="progress-label">
        <span>{label}</span>
        <span>{rounded}%</span>
      </div>
      <div className="progress-track">
        <div className="progress-fill" style={{ width: `${percent}%` }} />
      </div>
    </div>
  );
}
