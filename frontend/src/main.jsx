import React from "react";
import ReactDOM from "react-dom/client";
import { BrowserRouter } from "react-router";
import App from "./App";
import "./index.css";
import "./motion.css"; // every animation, on top of the other styles
import { startSlidingPills } from "./utils/motion";

// The chosen tab's background slides to the next one (utils/motion.js).
startSlidingPills();

ReactDOM.createRoot(document.getElementById("root")).render(
  <React.StrictMode>
    <BrowserRouter>
      <App />
    </BrowserRouter>
  </React.StrictMode>
);
