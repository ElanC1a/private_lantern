import { useState } from "react";
import { useNavigate } from "react-router";
import { comparableScans, comparePair, comparisonName } from "../api/library";
import { useT } from "../i18n";

// Compares a scan with an earlier scan of the same room (api/library.js comparePair), picked from
// My scans, then goes to My scans' Comparisons tab, where the comparison is listed with its
// progress and opens in the before/after viewer when it is done. Shown after a recording
// (ScanResult.jsx) and next to a scan in the viewer (ScanViewer.jsx); on My scans itself two scans
// are compared by dragging one onto the other, or by choosing both and pressing Compare.
//   after        the scan that was just recorded (or is open in the viewer): the "after"; only the
//                earlier one, the "before", is picked
//   afterFields  { mode, name?, … } of the `after` scan: comparing saves it in My scans too (see
//                library.js saveScan), as the person asked to keep it by comparing it.
// A scan that is still processing can be picked: the comparison waits until both are ready.
export default function ComparePicker({ after, afterFields = null }) {
  const t = useT();
  const navigate = useNavigate();
  const scans = comparableScans();
  const others = scans.filter((s) => s.id !== after);
  // Newest first: the newest other one is suggested.
  const [before, setBefore] = useState(others[0]?.id ?? "");
  const [name, setName] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);

  if (others.length === 0) {
    return <p className="muted compare-picker">{t("recording.compare.none")}</p>;
  }

  async function compare(event) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const pair = await comparePair(name.trim() || comparisonName(), before, after, afterFields);
      navigate("/scans", { state: { compared: pair.id } }); // My scans opens its Comparisons tab on it
    } catch (err) {
      setError(err);
      setBusy(false);
    }
  }

  // The after scan is not in the list when it is not saved yet; when it is, it is shown but
  // cannot be picked.
  return (
    <form className="compare-picker" onSubmit={compare}>
      <strong>{t("recording.compare.title")}</strong>
      <label>
        <span className="label">{t("recording.compare.before")}</span>
        <select value={before} onChange={(e) => setBefore(e.target.value)}>
          {scans.map((s) => (
            <option key={s.id} value={s.id} disabled={s.id === after}>
              {s.label}
            </option>
          ))}
        </select>
      </label>
      <label>
        <span className="label">{t("recording.name")}</span>
        <input value={name} onChange={(e) => setName(e.target.value)} placeholder={t("recording.compare.placeholder")} />
      </label>
      <button className="button" disabled={busy || !before || before === after}>
        {busy ? t("recording.starting") : t("recording.compare.submit")}
      </button>
      {error && (
        <p className="error" role="alert" lang={error.lang}>
          {error.message} {error.hint && <span className="muted">{error.hint}</span>}
        </p>
      )}
    </form>
  );
}
