import { useId } from "react";

// The RoomReset mark: the R of the room as it was (behind, amber edge), the R of the room reset
// (in front) and the return arrow between them. The same drawing as the tab icon
// (public/favicon.svg), part for part (back, arrow, front), so a new favicon's paths drop in here.
// Not that file's <style>: inline, it would style the whole page and follow the system's dark
// mode. The colours are in App.css (.brand-mark-*) and follow the page's light/dark switch.
//
//   size   width and height in px
//   small  for a mark of about 32px or less (the header): thicker outlines and no arrow, as the
//          tab icon draws itself at 24px and less
// Decoration only: the link or text around it gives the name.
export default function BrandMark({ size = 28, small = false, className = "" }) {
  const fade = `brand-fade${useId()}`; // the arrow's gradient, unique on the page
  return (
    <svg
      className={`brand-mark${small ? " brand-mark-small" : ""} ${className}`.trim()}
      width={size}
      height={size}
      viewBox="0 0 512 512"
      aria-hidden="true"
      focusable="false"
    >
      <path
        className="brand-mark-back"
        d="M45 354H110V240H162L223 354H295L227 230C264 214 284 182 284 139C284 76 242 35 170 35H45ZM110 187V89H157C198 89 216 107 216 139C216 171 198 187 158 187Z"
      />
      {!small && (
        <g className="brand-mark-arrow">
          <linearGradient id={fade} gradientUnits="userSpaceOnUse" x1="69" y1="403" x2="167" y2="461">
            <stop className="brand-mark-from" offset="0" />
            <stop className="brand-mark-to" offset=".84" />
          </linearGradient>
          <path fill={`url(#${fade})`} d="M84 392H66V462A9 9 0 0 0 75 471H170V453H84Z" />
          <path className="brand-mark-head" d="M180 462L144 498H120L156 462L120 426H144Z" />
        </g>
      )}
      <path
        className="brand-mark-front"
        d="M217 477H282V363H334L394 477H467L399 353C435 337 456 306 456 262C456 199 414 158 341 158H217ZM282 310V212H329C369 212 388 230 388 262C388 294 369 310 329 310Z"
      />
    </svg>
  );
}
