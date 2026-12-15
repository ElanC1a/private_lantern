import { Link } from "react-router";
import "./About.css";
import { usePageTitle } from "../utils/page";
import { useT } from "../i18n";

// The three steps of a hand-over check, in the order a user does them (texts in i18n/en.js, de.js).
const STEPS = ["about.step1", "about.step2", "about.step3"];

// Who built which part (same as the Team table in the README).
const TEAM = [
  { name: "Murat", part: "about.part.frontend" },
  { name: "Glib", part: "about.part.api" },
  { name: "Vincent", part: "about.part.reconstruction" },
  { name: "Robin", part: "about.part.changes" },
];

export default function About() {
  const t = useT();
  usePageTitle(t("about.pageTitle"), { description: t("about.pageDescription") });
  return (
    <article className="about">
      <h1>{t("about.title")}</h1>
      <p className="about-lead">{t("about.lead")}</p>

      <section>
        <h2 className="label">{t("about.howItWorks")}</h2>
        <ol className="about-steps">
          {STEPS.map((step, i) => (
            <li key={step}>
              <span className="about-step-number" aria-hidden="true">
                {i + 1}
              </span>
              <div>
                <h3>{t(`${step}.title`)}</h3>
                <p>{t(`${step}.text`)}</p>
              </div>
            </li>
          ))}
        </ol>
      </section>

      <section>
        <h2 className="label">{t("about.team")}</h2>
        <dl className="about-team">
          {TEAM.map((member) => (
            <div key={member.name}>
              <dt>{member.name}</dt>
              <dd>{t(member.part)}</dd>
            </div>
          ))}
        </dl>
      </section>

      <div className="about-actions">
        <Link to="/scan" className="button">
          {t("common.startScan")}
        </Link>
        <Link to="/scans" state={{ examples: true }} className="button secondary">
          {t("common.exploreExamples")}
        </Link>
      </div>
    </article>
  );
}
