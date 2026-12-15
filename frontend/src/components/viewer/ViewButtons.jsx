import { OverviewIcon, PanIcon, TurnLeftIcon, TurnRightIcon, ZoomInIcon, ZoomOutIcon } from "../Icons";
import { COMMANDS } from "./viewCommands";
import { useT } from "../../i18n";

// The buttons that move the 3D view, in its bottom right corner (Orbit and Measure; Walk has its
// own pad): zoom out and in, pan, turn left, back to the overview, turn right. A tap or a click
// each, so the view can be moved with one finger or one pointer and no dragging, pinching or
// second finger. They send the same commands as the keys (viewCommands.js), so the view glides
// the same way.
//
//   onCommand(command)  runs a command (the page: the overview is its own request, the rest go
//                       to the 3D view)
//   panDrag, onPanDrag  the Pan switch: while it is on, dragging with one finger (or the left
//                       mouse button) pans instead of turning
export default function ViewButtons({ onCommand, panDrag, onPanDrag }) {
  const t = useT();
  const button = (label, command, Icon, className = "") => (
    <button type="button" className={`view-button ${className}`} aria-label={label} title={label} onClick={() => onCommand(command)}>
      <Icon />
    </button>
  );
  return (
    <div className="view-buttons" role="group" aria-label={t("viewer.buttons.label")}>
      {button(t("viewer.buttons.zoomOut"), COMMANDS.zoomOut, ZoomOutIcon)}
      {button(t("viewer.buttons.zoomIn"), COMMANDS.zoomIn, ZoomInIcon)}
      <button
        type="button"
        className="view-button"
        aria-pressed={panDrag}
        aria-label={t("viewer.buttons.pan")}
        title={t("viewer.buttons.panTitle")}
        onClick={() => onPanDrag(!panDrag)}
      >
        <PanIcon />
      </button>
      {button(t("viewer.turnLeft"), COMMANDS.turnLeft, TurnLeftIcon)}
      {button(t("viewer.buttons.reset"), COMMANDS.overview, OverviewIcon)}
      {button(t("viewer.turnRight"), COMMANDS.turnRight, TurnRightIcon)}
    </div>
  );
}
