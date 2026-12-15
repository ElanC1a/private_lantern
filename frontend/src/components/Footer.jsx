import { Link } from "react-router";
import { useT } from "../i18n";

// The strip at the bottom of every page inside <Layout />.
export default function Footer() {
  const t = useT();
  return (
    <footer className="footer">
      <p>
        <span className="footer-name">ROOMRESET</span>
        <span className="footer-credits">{t("footer.credits")}</span>
      </p>
      <nav className="footer-links" aria-label={t("footer.label")}>
        <Link to="/about">{t("footer.about")}</Link>
        <Link to="/scans">{t("nav.myScans")}</Link>
        <Link to="/scan">{t("nav.newScan")}</Link>
      </nav>
    </footer>
  );
}
