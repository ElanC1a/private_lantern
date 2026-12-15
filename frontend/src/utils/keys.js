// Arrow keys for a group of buttons that work as one control (a segmented switch: role
// "radiogroup" or "tablist"). Put it on the group: <div role="radiogroup" onKeyDown={arrowKeys}>.
// Left/Up picks the previous button, Right/Down the next, Home/End the first/last, wrapping
// around, as native radio buttons do. Tab still walks through them one by one.
const STEP = { ArrowLeft: -1, ArrowUp: -1, ArrowRight: 1, ArrowDown: 1 };

export function arrowKeys(event) {
  const buttons = [...event.currentTarget.querySelectorAll("button:not(:disabled)")];
  const at = buttons.indexOf(document.activeElement);
  if (at < 0) return;
  let next;
  if (event.key in STEP) next = (at + STEP[event.key] + buttons.length) % buttons.length;
  else if (event.key === "Home") next = 0;
  else if (event.key === "End") next = buttons.length - 1;
  else return;
  event.preventDefault(); // the arrows would otherwise scroll the page
  buttons[next].focus();
  buttons[next].click();
}
