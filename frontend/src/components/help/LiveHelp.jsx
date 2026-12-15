import { useT } from "../../i18n";
import HelpButton from "../HelpButton";
import { HintRow, Hints, Legend, Row, Section, Swatch } from "./parts";

// The Live scan's tutorial (pages/LiveScan.jsx), behind the "?" before the scan and over the
// camera. The same sections, in the same order and with the same swatches, as the AR scan's
// (ArHelp.jsx): the two views show the same things the same way (components/scan/). What it says
// follows the code: the points of components/live/StructureOverlay.jsx, the frame choice and hints
// of components/live/frameGate.js, the map of LiveMinimap.jsx, the page's SECTORS and
// SERVER_WARNINGS, the server's hints (backend/live/feedback.py). Change it when they change.
export default function LiveHelp({ tone = "page", className = "" }) {
  const t = useT();
  return (
    <HelpButton label={t("newscan.live.label")} title={t("newscan.live.label")} tone={tone} seenKey="live" className={className}>
      <p>{t("newscan.live.intro")}</p>

      <Section label={t("newscan.help.dots")}>
        <p>{t("newscan.live.dots")}</p>
        <Legend>
          <Row swatch={<Swatch kind="sent" />}>
            <strong>{t("newscan.help.green")}</strong> {t("newscan.live.greenText")}
          </Row>
          <Row swatch={<Swatch kind="confirmed" />}>
            <strong>{t("newscan.help.blue")}</strong> {t("newscan.live.blueText")}
          </Row>
        </Legend>
        <p>{t("newscan.live.dotsNote")}</p>
      </Section>

      <Section label={t("newscan.help.frames")}>
        <p>{t("newscan.live.frames")}</p>
      </Section>

      <Section label={t("newscan.help.map")}>
        <p>{t("newscan.help.mapIntro")}</p>
        <Legend>
          <Row swatch={<Swatch kind="map-filmed" />}>{t("newscan.live.mapFilmed")}</Row>
          <Row swatch={<Swatch kind="map-missing" />}>{t("newscan.live.mapMissing")}</Row>
          <Row swatch={<Swatch kind="map-path" />}>{t("newscan.live.mapPath")}</Row>
          <Row swatch={<Swatch kind="map-start" />}>{t("newscan.help.mapStart")}</Row>
        </Legend>
        <p>{t("newscan.live.mapNote")}</p>
      </Section>


      <Section label={t("newscan.help.instructions")}>
        <p>{t("newscan.help.instructionsIntro")}</p>
        <Hints>
          <HintRow level="warn" message={t("newscan.live.hint.lostTrack")}>
            {t("newscan.live.hint.fromServer")}
          </HintRow>
          <HintRow level="warn" message={t("newscan.live.hint.tooDark")} />
          <HintRow level="warn" message={t("newscan.help.hint.tooFast")} />
          <HintRow level="warn" message={t("newscan.live.hint.nothing")}>
            {t("newscan.live.hint.nothingWhy")}
          </HintRow>
          <HintRow level="warn" message={t("newscan.help.hint.blurry")} />
          <HintRow level="info" message={t("newscan.help.hint.onlyTurning")}>
            {t("newscan.help.hint.onlyTurningWhy")}
          </HintRow>
          <HintRow level="info" message={t("newscan.live.hint.keepGoing")}>
            {t("newscan.live.hint.keepGoingWhy")}
          </HintRow>
          <HintRow level="ok" message={t("newscan.help.hint.complete")} />
        </Hints>
      </Section>

      <Section label={t("newscan.help.scanningWell")}>
        <ol>
          <li>{t("newscan.live.well1")}</li>
          <li>{t("newscan.live.well2")}</li>
          <li>{t("newscan.live.well3")}</li>
          <li>
            {t("newscan.help.finishBefore")} <strong>{t("newscan.help.finishScan")}</strong>. <strong>{t("newscan.help.finishAnyway")}</strong>{" "}
            {t("newscan.help.finishAfter")}
          </li>
        </ol>
      </Section>
    </HelpButton>
  );
}
