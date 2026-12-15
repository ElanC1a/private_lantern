import { lazy, Suspense } from "react";
import { Navigate, Route, Routes, useLocation } from "react-router";
import ErrorBoundary from "./components/ErrorBoundary";
import Layout from "./components/Layout";
import { useT } from "./i18n";
import Welcome from "./pages/Welcome";
import ScanList from "./pages/ScanList";
import Scan from "./pages/Scan";
import About from "./pages/About";
import NotFound from "./pages/NotFound";

import "./App.css";

// The viewer pulls in Three.js (big), so it is only downloaded when someone opens a scan.
const ScanViewer = lazy(() => import("./pages/ScanViewer"));
const AlignmentDebug = import.meta.env.DEV && lazy(() => import("./pages/AlignmentDebug"));

// Which URL shows which page. The welcome page is full screen; all others are wrapped
// in <Layout /> (header + nav).
export default function App() {
  const t = useT();
  return (
    <Routes>
      <Route path="/" element={<ErrorBoundary><Welcome /></ErrorBoundary>} />
      <Route element={<Layout />}>
        {AlignmentDebug && <Route path="/debug/alignment" element={
          <Suspense fallback={<p className="muted" role="status">{t("common.loadingViewer")}</p>}><AlignmentDebug /></Suspense>
        } />}
        <Route path="/scans" element={<ScanList />} />
        <Route path="/about" element={<About />} />
        {/* Every way to scan (AR, Live, Upload) is on one page; the old addresses lead there. */}
        <Route path="/scan" element={<Scan />} />
        <Route path="/xr" element={<ToMode mode="xr" />} />
        <Route path="/live" element={<ToMode mode="live" />} />
        <Route path="/upload" element={<ToMode mode="upload" />} />
        <Route
          path="/scans/:id"
          element={
            <Suspense fallback={<p className="muted" role="status">{t("common.loadingViewer")}</p>}>
              <ScanViewer />
            </Suspense>
          }
        />
        <Route path="*" element={<NotFound />} />
      </Route>
    </Routes>
  );
}

// /live?scan=<id> → /scan?mode=live&scan=<id>: links shared before the pages were merged still work.
function ToMode({ mode }) {
  const params = new URLSearchParams(useLocation().search);
  params.set("mode", mode);
  return <Navigate to={`/scan?${params}`} replace />;
}
