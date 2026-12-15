import { useT } from "../../i18n";
import HelpButton from "../HelpButton";
import { HintRow, Hints, Legend, Row, Section, Swatch } from "./parts";

// The AR scan's tutorial (pages/XrScan.jsx), behind the "?" before the scan and over the camera.
// The same sections, in the same order and with the same swatches, as the Live scan's (LiveHelp.jsx):
// the two views show the same things the same way (components/scan/). What it says follows the
// code: the dots of components/xr/roomMap.js (states, MIN_PARALLAX, CONFIRM_RANGE) drawn by
// pointsLayer.js, hidden by occlusion.js; the keyframes of keyframes.js and capture.js; the map of
// Minimap.jsx; the frame count in the top bar (pages/XrScan.jsx); the instructions of keyframes.js,
// capture.js and roomMap.js guide(). Change it when they change. `contained` in the AR view: the
// dialog stays inside the WebXR dom-overlay element (HelpButton.jsx).
export default function ArHelp({ tone = "page", contained = false, className = "" }) {
  const t = useT();
  return (
    <HelpButton label={t("newscan.ar.label")} title={t("newscan.ar.label")} tone={tone} contained={contained} seenKey="ar" className={className}>
      <p>{t("newscan.ar.intro")}</p>

      <Section label={t("newscan.help.dots")}>
        <p>{t("newscan.ar.dots")}</p>
        <Legend>
          <Row swatch={<Swatch kind="seen" />}>
            <strong>{t("newscan.ar.amber")}</strong> {t("newscan.ar.amberText")}
          </Row>
          <Row swatch={<Swatch kind="sent" />}>
            <strong>{t("newscan.help.green")}</strong> {t("newscan.ar.greenText")}
          </Row>
          <Row swatch={<Swatch kind="confirmed" />}>
            <strong>{t("newscan.help.blue")}</strong> {t("newscan.ar.blueText")}
          </Row>
        </Legend>
        <p>{t("newscan.ar.dotsNote")}</p>
      </Section>

      <Section label={t("newscan.help.frames")}>
        <p>{t("newscan.ar.frames")}</p>
      </Section>

      <Section label={t("newscan.help.map")}>
        <p>{t("newscan.help.mapIntro")}</p>
        <Legend>
          <Row swatch={<Swatch kind="map-filmed" />}>{t("newscan.ar.mapFilmed")}</Row>
          <Row swatch={<Swatch kind="map-missing" />}>{t("newscan.ar.mapMissing")}</Row>
          <Row swatch={<Swatch kind="map-path" />}>{t("newscan.ar.mapPath")}</Row>
          <Row swatch={<Swatch kind="map-start" />}>{t("newscan.help.mapStart")}</Row>
        </Legend>
        <p>{t("newscan.ar.mapNote")}</p>
      </Section>


      <Section label={t("newscan.help.instructions")}>
        <p>{t("newscan.help.instructionsIntro")}</p>
        <Hints>
          <HintRow level="warn" message={t("newscan.ar.hint.trackingLost")} />
          <HintRow level="warn" message={t("newscan.help.hint.tooFast")} />
          <HintRow level="warn" message={t("newscan.ar.hint.walkSlower")}>
            {t("newscan.ar.hint.walkSlowerWhy")}
          </HintRow>
          <HintRow level="warn" message={t("newscan.help.hint.blurry")} />
          <HintRow level="warn" message={t("newscan.ar.hint.nothing")}>
            {t("newscan.ar.hint.nothingWhy")}
          </HintRow>
          <HintRow level="info" message={t("newscan.help.hint.onlyTurning")}>
            {t("newscan.help.hint.onlyTurningWhy")}
          </HintRow>
          <HintRow level="info" message={t("newscan.ar.hint.turnRight")}>
            {t("newscan.ar.hint.turnRightWhy")}
          </HintRow>
          <HintRow level="info" message={t("newscan.ar.hint.everySide")} />
          <HintRow level="ok" message={t("newscan.help.hint.complete")} />
        </Hints>
      </Section>

      <Section label={t("newscan.help.scanningWell")}>
        <ol>
          <li>{t("newscan.ar.well1")}</li>
          <li>{t("newscan.ar.well2")}</li>
          <li>{t("newscan.ar.well3")}</li>
          <li>
            {t("newscan.help.finishBefore")} <strong>{t("newscan.help.finishScan")}</strong>. <strong>{t("newscan.help.finishAnyway")}</strong>{" "}
            {t("newscan.help.finishAfter")}
          </li>
        </ol>
      </Section>
    </HelpButton>
  );
}
