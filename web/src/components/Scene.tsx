/** The paper-cut landscape behind the home and login pages. */
export function Scene() {
  return (
    <svg className="scene" viewBox="0 0 1200 430" preserveAspectRatio="xMaxYMax slice" aria-hidden="true">
      <g className="scene-sun">
        <circle cx="905" cy="128" r="104" fill="none" strokeWidth="20" strokeLinecap="round" strokeDasharray="8 46.45" className="s-coral" />
        <circle cx="905" cy="128" r="74" className="f-sun" />
      </g>
      <path d="M0 250C150 165 300 185 430 235C560 285 700 170 860 200C1000 226 1100 176 1200 206V430H0Z" className="f-h1" />
      <path d="M0 312C180 228 340 270 520 300C700 330 820 238 1000 268C1100 285 1160 262 1200 252V430H0Z" className="f-h2" />
      <path d="M188 284v-46a30 30 0 0 1 60 0v46Z" className="f-coral" />
      <path d="M254 288v-30a23 23 0 0 1 46 0v34Z" className="f-panel" />
      <path d="M208 284v-24a10 10 0 0 1 20 0v24Z" className="f-sun" />
      <path d="M968 276a78 78 0 0 1 156 0Z" className="f-panel" />
      <path d="M1046 198v78M1006 209C994 232 992 254 994 276M1086 209C1098 232 1100 254 1098 276M978 240H1114" fill="none" strokeWidth="3" className="s-h2" />
      <path d="M1030 276C1012 262 1012 242 1022 230C1036 242 1038 260 1030 276ZM1062 276C1052 256 1060 240 1074 234C1082 252 1076 268 1062 276Z" className="f-leaf" />
      <g className="f-panel">
        <rect x="677" y="196" width="6" height="112" rx="3" />
        <ellipse cx="680" cy="164" rx="10" ry="33" />
        <ellipse cx="680" cy="164" rx="10" ry="33" transform="rotate(120 680 197)" />
        <ellipse cx="680" cy="164" rx="10" ry="33" transform="rotate(240 680 197)" />
      </g>
      <circle cx="680" cy="197" r="8" className="f-coral" />
      <path d="M0 368C200 300 420 346 640 358C860 370 1010 318 1200 342V430H0Z" className="f-h3" />
      <path d="M548 430C600 404 520 388 596 372C644 362 622 354 646 358L664 359C652 368 700 374 650 388C604 402 700 412 684 430Z" className="f-sky" />
      <g className="f-leaf">
        <ellipse cx="70" cy="352" rx="13" ry="46" />
        <ellipse cx="38" cy="384" rx="12" ry="38" transform="rotate(-48 38 384)" />
        <ellipse cx="102" cy="384" rx="12" ry="38" transform="rotate(48 102 384)" />
        <rect x="67" y="380" width="6" height="50" />
      </g>
      <g className="f-coral">
        <ellipse cx="1150" cy="366" rx="12" ry="40" />
        <ellipse cx="1122" cy="394" rx="11" ry="34" transform="rotate(-50 1122 394)" />
        <ellipse cx="1178" cy="394" rx="11" ry="34" transform="rotate(50 1178 394)" />
        <rect x="1147" y="390" width="6" height="40" />
      </g>
    </svg>
  );
}

/** The low hills at the foot of every other page. */
export function Hills() {
  return (
    <svg className="hills" viewBox="0 0 1200 90" preserveAspectRatio="none" aria-hidden="true">
      <path d="M0 56C200 8 420 18 640 46C860 72 1020 18 1200 34V90H0Z" className="f-h2" />
      <path d="M0 76C240 38 500 84 760 66C960 52 1080 72 1200 58V90H0Z" className="f-h3" />
    </svg>
  );
}

export function Logo() {
  return (
    <span className="logo">
      <svg width="34" height="34" viewBox="0 0 34 34" aria-hidden="true">
        <circle cx="17" cy="17" r="13" fill="none" strokeWidth="7" strokeLinecap="round" strokeDasharray="1 9.2" className="s-coral" />
        <circle cx="17" cy="17" r="8" className="f-sun" />
      </svg>
      puffgpt
    </span>
  );
}
