import { requirementLines } from "../../api/videoRules";
import { useT } from "../../i18n";
import HelpButton from "../HelpButton";
import { Section } from "./parts";

// The Upload page's tutorial (pages/Upload.jsx): how to film and what a video needs, the latter
// from the server's rules (GET /api/scans/video-requirements, api/videoRules.js), so it lists
// exactly what the server enforces. `rules` null while loading; `rulesError` if they failed
// (the page also says so next to the picker).
export default function UploadHelp({ rules, rulesError, className = "" }) {
  const t = useT();
  return (
    <HelpButton label={t("newscan.uploadHelp.label")} title={t("newscan.uploadHelp.label")} seenKey="upload" className={className}>
      <p>{t("newscan.uploadHelp.intro")}</p>

      <Section label={t("newscan.uploadHelp.needs")}>
        {rules ? (
          <dl className="help-terms">
            {requirementLines(rules).map(({ label, text }) => (
              <div key={label}>
                <dt>{label}</dt>
                <dd>{text}</dd>
              </div>
            ))}
          </dl>
        ) : rulesError ? (
          <p>{t("newscan.uploadHelp.rulesError", { error: rulesError.message })}</p>
        ) : (
          <p>{t("common.loading")}</p>
        )}
      </Section>

      <Section label={t("newscan.uploadHelp.after")}>
        <p>
          {t("newscan.uploadHelp.afterBefore")} <strong>{t("newscan.uploadHelp.afterButton")}</strong>{" "}
          {t("newscan.uploadHelp.afterAfter")}
        </p>
      </Section>
    </HelpButton>
  );
}
