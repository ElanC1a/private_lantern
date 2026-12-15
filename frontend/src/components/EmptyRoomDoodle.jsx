// The empty Scans tab's picture: a hand-drawn empty room, one lonely chair, two dust bunnies and a
// phone on a tripod waiting to scan it. Only decoration (aria-hidden). Strokes are theme colours
// (App.css .doodle-*), so it follows light and dark; the slow motion is in motion.css, off when
// less motion is asked for and in lite mode.
export default function EmptyRoomDoodle() {
  return (
    <svg className="doodle" viewBox="0 0 320 200" aria-hidden="true" focusable="false" fill="none" strokeLinecap="round" strokeLinejoin="round">
      {/* the room: back wall, the edges of floor and ceiling running out to the viewer */}
      <g className="doodle-room" strokeWidth="1.6">
        <path d="M92 42 Q160 39 229 41 Q231 86 230 131 Q160 133 91 130 Q89 86 92 42Z" />
        <path d="M92 42 L46 10 M229 41 L276 9 M91 130 L36 186 M230 131 L286 187" />
        <path d="M36 186 Q60 187 82 185 M240 186 Q264 188 286 187" strokeDasharray="1 6" />
      </g>
      {/* a window with its cross, and a sparkle of light */}
      <g className="doodle-room" strokeWidth="1.4">
        <path d="M152 58 Q178 56 204 58 Q205 78 203 98 Q178 99 151 97 Q150 78 152 58Z" />
        <path d="M177 58 Q178 78 177 97 M152 77 Q178 79 204 77" />
      </g>
      <path className="doodle-accent doodle-sparkle" strokeWidth="1.4" d="M216 54 v8 M212 58 h8" />
      {/* the lonely chair */}
      <g className="doodle-ink" strokeWidth="1.8">
        <path d="M68 150 Q82 148 97 150 L95 116 Q96 113 99 115" />
        <path d="M70 150 L69 172 M95 150 L96 172 M74 156 L74 166 M91 156 L91 166" />
      </g>
      {/* dust bunnies, a big one and a small one */}
      <g className="doodle-bunny doodle-room" strokeWidth="1.3">
        <path d="M132 176 q-6 -2 -4 -8 q-1 -6 6 -6 q3 -5 9 -1 q6 -2 7 4 q5 3 1 8 q1 5 -6 4 q-3 3 -8 1 q-4 1 -5 -2Z" />
        <circle className="doodle-eye" cx="138" cy="169" r="0.9" />
        <circle className="doodle-eye" cx="144" cy="169" r="0.9" />
      </g>
      <g className="doodle-bunny doodle-bunny-small doodle-room" strokeWidth="1.2">
        <path d="M165 168 q-4 -1 -2 -5 q0 -4 4 -3 q3 -3 6 0 q4 0 2 4 q2 3 -2 4 q-3 2 -5 0 q-2 1 -3 0Z" />
      </g>
      {/* the phone on its tripod, its scan reaching into the room */}
      <g className="doodle-ink" strokeWidth="1.8">
        <path d="M236 142 L220 182 M236 142 L237 184 M236 142 L253 181" />
        <path d="M228 116 Q236 115 245 116 Q246 129 245 141 Q236 142 228 141 Q227 129 228 116Z" />
        <path d="M234 137 h4" />
      </g>
      <g className="doodle-accent doodle-scan" strokeWidth="1.6">
        <path d="M220 120 Q214 128 220 137" />
        <path d="M211 113 Q201 128 211 144" />
        <path d="M202 106 Q188 128 202 151" />
      </g>
    </svg>
  );
}
