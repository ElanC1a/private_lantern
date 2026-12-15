// One colour and one shape per kind of change, shared by the 3D markers (ChangeMarkers.jsx), the
// list and its headings (ChangeList.jsx, ChangeGroups.jsx: the legend) and the 404 page. The
// shape tells the kinds apart without colour: new a dot, missing a ring (an empty place), moved a
// diamond. The colours are from the Okabe–Ito palette, which stays apart for the common kinds of
// colour blindness (red and green do not): vermillion for missing (where red was), orange for
// moved, sky blue for new (where green was). All three are at least 4:1 on the dark 3D view.
export const CHANGE_COLORS = {
  moved: "#e69f00",
  missing: "#d55e00",
  new: "#56b4e9",
};

export const CHANGE_SHAPES = {
  moved: "diamond",
  missing: "ring",
  new: "dot",
};
